#!/usr/bin/env python3
# groom_recheck.py —— 合入前复核：评估是不是还对着**当前集成状态**
#
# 新 PR 用 --draft-key 从本地复核，开单后加 --pr-url 登记。旧 PR 仍能读正文。
# 一条本地 groom 不可能看见所有并发草稿。本脚本不假装能看见；它保证的确定性事实：
#   1. 评估记录字段齐全、枚举合法、没有重复字段；人的批准绑定到同一次评估与同一份内容；
#   2. assessed_commit 存在且是 base 祖先；从它到 base 的相关知识变化 → 过期；
#   3. 每个新增/修改的 Case 都必须有评估记录，且提交内容的规范化哈希等于评估内容哈希；
#   4. 人的决定要能授权该动作（reject/defer/covered 不授权新增或修改）；
#   5. PR 新增 case 与 base 前进期间新增 case 有显著词法重叠 → 报可能重复，要求人复核。
#
# 用法：
#   python3 scripts/groom_recheck.py --draft-key <key> --base origin/main --head HEAD
#   python3 scripts/groom_recheck.py --draft-key <key> --base origin/main --head <sha> --pr-url <url>
#   python3 scripts/groom_recheck.py --pr-body-file /tmp/pr.md --base origin/main  # 旧 PR
#
# 退出码：0 = 无需动作；2 = 过期/未决/可能撞车；3 = 参数或 git 不可用。

import argparse
import io
import os
import re
import subprocess
import sys
from pathlib import Path

from _lexical import tokens_of
from groom_causality import REVIEW_SCHEMA
from groom_common import (
    SET_LIKE_FIELDS, canonical_case_content, canonical_content_sha, dump_json,
    case_fingerprint, draft_cases, find_drafts, is_ancestor, load_assessment, normalize_commit,
    now_iso, repo_root, run_git, shared_inbox, stable_sha,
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


def _file_cases(repo, commit, path):
    data = _show(repo, commit, path, required=True)
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, list) or not cases:
        raise GitReadError(f"已改动文件 {commit}:{path} 缺少可读取的 Case 或 id")
    by_id = {}
    for case in cases:
        cid = str(case.get("id") or "") if isinstance(case, dict) else ""
        if not cid or cid in by_id:
            raise GitReadError(f"{path} 缺少案例编号或编号重复：{cid}")
        by_id[cid] = case
    return by_id


def _knowledge_file(path):
    return (path.startswith("knowledge/") and path.endswith(".yaml")
            and path != "knowledge/_index.yaml" and not path.startswith("knowledge/_index/"))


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


def _diff_cases(repo: Path, older: str, newer: str):
    args = ["diff", "--name-status", "-z", "--no-renames", f"{older}..{newer}", "--", "knowledge"]
    proc = run_git(args, cwd=repo, check=False)
    out = []
    if proc.returncode != 0:
        raise GitReadError(f"git diff {older}..{newer} 失败：{proc.stderr.strip()}")
    fields = iter(proc.stdout.split("\0"))
    for status in fields:
        if not status:
            break
        path = next(fields)
        if not _knowledge_file(path):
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
    if assessed == base:
        return []
    added_pr = [c for c in _changed_cases(repo, base, head) if c["is_new"]]
    if not added_pr:
        return []
    main_cases = [(c["id"], c["path"], _case_text(c["case"]))
                  for c in _changed_cases(repo, assessed, base, allow_removal=True) if c["is_new"]]
    out = []
    for item in added_pr:
        case = item["case"]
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


def _changed_cases(repo: Path, base: str, head: str, *, allow_removal=False):
    """逐条读取新增或修改的案例。重命名按删除和新增分别处理。"""
    out = []
    seen = set()
    for status, path in _diff_cases(repo, base, head):
        if status[0] not in ("A", "M"):
            continue
        current = _file_cases(repo, head, path)
        original = _file_cases(repo, base, path) if status[0] == "M" else {}
        if not allow_removal and original.keys() - current.keys():
            raise GitReadError(f"本批不能删除或改名原有案例：{path}")
        changed = [cid for cid, case in current.items() if case != original.get(cid)]
        # 仅改排版时也交给下游判定「无增量」，不能悄悄跳过整份文件。
        for cid in changed or current:
            if cid in seen:
                raise GitReadError(f"本批重复修改案例 {cid}，请核对 {path}")
            seen.add(cid)
            case = current[cid]
            out.append({"status": status[0], "path": path, "case": case, "id": cid,
                        "is_new": cid not in original, "original": original.get(cid),
                        "content_sha256": canonical_content_sha(case)})
    return out


def _evidence_lines(text: str) -> tuple[str, ...]:
    """比较复盘正文时，忽略空行、注释和会话来源。"""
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
        if path in changed or re.fullmatch(r"postmortems/\d{4}-Q[1-4]/[^/]+\.md", path):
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


def _postmortem_issues(repo: Path, base: str, head: str):
    diff = run_git(["diff", "--no-renames", "--name-only", "--diff-filter=AM", "-z",
                    base, head, "--", "postmortems"], cwd=repo, check=False)
    if diff.returncode:
        raise GitReadError(f"读取复盘差异失败：{diff.stderr.strip()}")
    paths = {p for p in diff.stdout.split("\0")
             if p.endswith(".md") and "/inbox/" not in p and "/.done/" not in p}
    if not paths:
        return

    published = _published_postmortems(repo, base, paths)
    seen = {lines: path for path, lines in published.items()}
    for path in sorted(paths):
        doc = run_git(["show", f"{head}:{path}"], cwd=repo, check=False)
        if doc.returncode:
            raise GitReadError(f"读取 {head}:{path} 失败：{doc.stderr.strip()}")
        lines = _evidence_lines(doc.stdout)
        if not lines or lines == published.get(path):
            yield path, "复盘正文为空或没有变化"
        elif lines in seen:
            yield path, f"复盘正文与 {seen[lines]} 重复"
        else:
            seen[lines] = path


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

    markers = [dict(m) for m in body] if isinstance(body, list) else parse_markers(body)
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

    changed_cases = _changed_cases(repo, base, head)
    if not post_merge:
        for path, reason in _postmortem_issues(repo, base, head):
            add("error", "no-increment", f"{path}：{reason}", path=path)
    covered_ids = set()
    for case in changed_cases:
        if not post_merge and not case["is_new"]:
            path = case["path"]
            original = case["original"]
            if original and _case_values(original) == _case_values(case["case"]):
                add("error", "no-increment", f"{path}：案例字段没有变化", path=path)
        matching = [m for m in valid_markers if _marker_matches_case(m, case)]
        # 多条复盘可以引用同一案例。只有实际改动该案例的决定参与匹配。
        if len(matching) > 1:
            matching = [m for m in matching if m["human_decision"] != "covered"]
        if not matching:
            add("error", "case-without-provenance",
                f"找不到与 {case['id']} 对应的 Groom 评估记录。",
                case=case["id"], path=case["path"])
            continue
        if len(matching) > 1:
            add("error", "duplicate-provenance",
                f"{case['id']} 有多份评估记录（{len(matching)} 份）——先删掉旧的，不要叠放。",
                case=case["id"])
        marker = matching[0]
        if marker["category"] != case["case"].get("category"):
            add("error", "category-mismatch",
                f"{case['id']} 的评估分类与提交内容不一致，不能据此缩小复核范围。",
                case=case["id"])
        # 已合入的旧 PR 仍可按当时的批准收尾。新提交必须有单案例审核结论。
        if (not post_merge and marker.get("human_decision") in ("new_pattern", "variant")
                and (marker.get("causal_review") != "supported"
                     or marker.get("causal_schema") != REVIEW_SCHEMA)):
            add("error", "causal-review-required",
                f"{case['id']} 缺少通过的单案例因果审核，请重跑 groom 并重新登记。", case=case["id"])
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
                f"评估授权 {human}，但 PR 没有对应的新增/修改 Case。")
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
        diff = run_git(["diff", "--name-only", "-z", f"{assessed_resolved}..{base}", "--", "knowledge"],
                       cwd=repo, check=False)
        if diff.returncode != 0:
            raise GitReadError(f"读取评估后的知识变更失败：{diff.stderr.strip()}")
        changed = [p for p in diff.stdout.split("\0") if _knowledge_file(p)]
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


def local_record(inbox, draft, final_id="", *, closing=False):
    """按批准时的内容复核，记录原始草稿及配套材料，避免旧 PR 清掉新版草稿。"""
    from groom_record import assessment_record
    doc = load_assessment(inbox, draft.key)
    human = doc.get("human_decision") or {}
    if human.get("decision") in ("variant", "covered"):
        final_id = final_id or human.get("candidate_case")
    # 只有已合入的旧登记按原格式重算。收尾仍须逐项比对旧 submission_id。
    assessment = doc.get("assessment") or {}
    legacy = closing and "causal_review" not in assessment and "source_hashes" not in assessment
    record = assessment_record(doc, final_id, legacy=legacy)
    if record["proposed_novelty"] not in CLASSIFICATIONS - {"ambiguous"}:
        raise ValueError(f"{draft.key} 缺少具体推荐，请重新评估后再登记")
    if (record["draft"] != draft.key or record["human_decision"] not in ("new_pattern", "variant", "covered")
            or (doc.get("promotion_gate") or {}).get("blocked_reason")):
        raise ValueError(f"{draft.key} 没有有效的提交批准")
    files = [p.read_text(encoding="utf-8") if p else None
             for p in (draft.case_path, draft.postmortem_path, draft.sources_path)]
    cases = draft_cases(draft)
    if (len(cases) != 1 or case_fingerprint(cases[0]) != doc.get("draft_sha256")
            or canonical_content_sha(cases[0]) != record["assessed_content_sha256"]
            or (doc.get("source_sha256") and doc["source_sha256"] != stable_sha(files[:2]))):
        raise ValueError(f"{draft.key} 草稿或配套复盘在评估后有变化，请重评")
    if not legacy and human.get("decision") in ("new_pattern", "variant"):
        from groom_causality import promotion_issue
        if issue := promotion_issue(doc, draft.case_path, cases[0], closing=closing):
            raise ValueError(f"{draft.key} {issue}，请重评")
    record["files_sha256"] = stable_sha(files)
    return record


def local_records(root, specs):
    inbox = shared_inbox(root)
    drafts = {d.key: d for d in find_drafts(inbox)}
    records = {}
    for spec in specs:
        key, _, final_id = spec.partition("=")
        if key not in drafts or key in records:
            raise ValueError(f"草稿不存在或重复指定：{key}")
        records[key] = local_record(inbox, drafts[key], final_id)
    return list(records.values())


def submission_delta(root, base, head, records):
    """只比知识和季度复盘的路径、动作及前后 Git 对象，普通合并和压缩合并共用。"""
    diff = run_git(["diff", "--raw", "--no-abbrev", "--no-renames", "-z", base, head,
                    "--", "knowledge", "postmortems"], cwd=root, check=False)
    if diff.returncode:
        raise GitReadError(f"读取提交差异失败：{diff.stderr.strip()}")
    fields = diff.stdout.split("\0")
    changed = {path: meta for meta, path in zip(fields[::2], fields[1::2])
               if _knowledge_file(path)
               or re.fullmatch(r"postmortems/\d{4}-Q[1-4]/[^/]+\.md", path)}
    keys = {r["draft"] for r in records}
    reports = set()
    for path, meta in changed.items():
        if meta[-1] not in "AM":
            raise ValueError(f"本批不能删除或移动原有案例或复盘：{path}")
        if path.startswith("postmortems/"):
            key = Path(path).stem
            if key not in keys or key in reports:
                raise ValueError(f"季度复盘不在本批草稿清单中或重复提交：{path}")
            reports.add(key)
    for record in records:
        if record["human_decision"] == "covered" and record["draft"] not in reports:
            raise ValueError(f"{record['draft']} 缺少对应的季度复盘改动")
    return stable_sha([sorted(keys), changed])


def submission_id(url, head, record):
    return stable_sha([url, head, record])


def _register(entry, head, record, delta):
    entry["groom"] = {"head": head, "case_id": record["submitted_case_id"], "delta": delta}
    entry["submission_id"] = submission_id(entry["url"], head, record)


def refresh_registration(root, url, head, base, *, merged=None, expected=None):
    """同一 PR 返工后整批复核。收尾补登记还须核对原记录和实际合入的改动。"""
    import _pr_status as pr
    version = pr.ledger_sha256(root) or ""
    ledger = pr.load_ledger(root)
    batch = {k: v for k, v in ledger["prs"].items() if isinstance(v, dict) and v.get("url") == url}
    if not batch or any(not isinstance(v.get("groom"), dict) or not v["groom"].get("case_id")
                        or not v["groom"].get("head") for v in batch.values()):
        raise ValueError("没有该 PR 的完整本地登记，首次登记请指定全部 --draft-key")
    if merged and (batch != expected or any(v.get("state") != "merged" for v in batch.values())):
        raise ValueError("PR 状态或登记已变化，请重新检查")
    if not merged and any(v.get("state") not in ("open", "unknown") for v in batch.values()):
        raise ValueError("PR 已结束，不能按开放中的 PR 更新")
    specs = [f"{k}={v['groom']['case_id']}" for k, v in batch.items()]
    retry = ("确认变更项已获新批准后，用完整清单更新同一 PR 的登记。\n"
             "python3 scripts/groom_recheck.py --base <目标分支> --head <已推送提交号> "
             "--pr-url <原PR链接> " + " ".join(f"--draft-key {spec}" for spec in specs))
    try:
        records = local_records(root, specs)
    except ValueError as exc:
        if merged:
            raise
        raise ValueError(f"{exc}。仅对有变化的草稿重评。{retry}") from exc
    for record in records:
        old = batch[record["draft"]]
        if submission_id(url, old["groom"]["head"], record) != old.get("submission_id"):
            reason = f"{record['draft']} 的草稿、评估或决定已变化。"
            raise ValueError(reason + ("请核对合入记录" if merged else retry))
    findings, ctx = check(records, root, base, head, True)
    errors = [f["message"] for f in findings if f["severity"] == "error"]
    if errors:
        message = "；".join(errors)
        changed = {f["case"] for f in findings if f["code"] == "content-mismatch"}
        if changed and not merged:
            affected = [r["draft"] for r in records if r["submitted_case_id"] in changed
                        and r["human_decision"] != "covered"]
            message += ("\n请先让用户确认返工内容，仅对以下草稿同步改动、重新比对和独立复核："
                        + "、".join(affected) + "。用 groom_record.py 更新评估，"
                        "用户重新批准后用 groom_decide.py 记录决定。" + retry)
        raise ValueError(message)
    delta = submission_delta(root, ctx["base"], ctx["head"], records)
    if merged and delta != submission_delta(root, ctx["base"], merged, records):
        raise ValueError("最新提交与实际合入的案例或季度复盘不一致")
    for record in records:
        _register(batch[record["draft"]], ctx["head"], record, delta)
    pr.save_ledger(root, ledger, expect_sha=version)
    return batch


def save_pr(root, url, head, records, delta):
    """同批草稿一次写入已有的 pr-state.json，保留同一 PR 已查询到的状态。"""
    import _pr_status as pr
    args = argparse.Namespace(draft=records[0]["draft"], url=url, state="open", repo=None, platform=None)
    values, error = pr._validate_pr_args(args)
    if error:
        raise ValueError(error)
    version = pr.ledger_sha256(root) or ""
    ledger = pr.load_ledger(root)
    missing = {k for k, v in ledger["prs"].items() if isinstance(v, dict)
               and v.get("url") == url and v.get("groom")} - {r["draft"] for r in records}
    if missing:
        raise ValueError("请按原 PR 完整清单登记，缺少草稿：" + "、".join(sorted(missing)))
    for record in records:
        key = record["draft"]
        entry = ledger["prs"].get(key)
        if entry is None:
            entry = {k: values[k] for k in ("url", "platform", "repo", "number", "state")}
            entry.update(created_at=now_iso(), source="ledger")
        elif entry.get("url") != url or entry.get("state") in ("closed", "merged"):
            raise ValueError(f"{key} 已关联其他 PR 或 PR 已结束，请核对后再登记")
        _register(entry, head, record, delta)
        ledger["prs"][key] = entry
    pr.save_ledger(root, ledger, expect_sha=version)


def main():
    ap = argparse.ArgumentParser(description="Groom 合入前复核（stale assessment / 并发 PR）")
    ap.add_argument("--repo", default=None)
    ap.add_argument("--draft-key", action="append", help="草稿键，可重复。改编号时用 草稿键=最终案例编号")
    ap.add_argument("--refresh-pr", help="返工推送后，按原 PR 链接复核并更新整批草稿的本地登记")
    ap.add_argument("--pr-url", help="复核通过后，把已推送的提交和 PR 链接一起记入本地")
    ap.add_argument("--pr-body-file", default=None)
    ap.add_argument("--pr-body", default=None)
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
    if args.refresh_pr is not None:
        if (args.draft_key or args.pr_url is not None or args.pr_body_file or args.pr_body is not None
                or args.advisory or args.post_merge or not args.refresh_pr.strip()):
            ap.error("--refresh-pr 只用于已登记的 PR，不能指定新清单或正文")
        try:
            batch = refresh_registration(root, args.refresh_pr, args.head, args.base or default_base(root))
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"未更新 PR 登记：{exc}", file=sys.stderr)
            return 2
        head = next(iter(batch.values()))["groom"]["head"]
        print(dump_json({"ok": True, "head": head, "drafts": sorted(batch)}) if args.json
              else f"已更新 {len(batch)} 份草稿的登记，提交 {head[:12]}")
        return 0
    if args.pr_url is not None and (not args.pr_url.strip() or not args.draft_key or args.advisory):
        ap.error("--pr-url 需要 --draft-key，不能与 --advisory 同用")
    if args.draft_key:
        if args.pr_body_file or args.pr_body is not None or args.post_merge:
            ap.error("--draft-key 用于本地提交复核，不和 PR 正文或 --post-merge 混用")
        try:
            body = local_records(root, args.draft_key)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"本地复核失败：{exc}", file=sys.stderr)
            return 2
    elif args.pr_body_file:
        body = Path(args.pr_body_file).read_text(encoding="utf-8")
    elif args.pr_body is not None:
        body = args.pr_body
    else:
        body = sys.stdin.read()

    base = args.base or default_base(root)
    if args.base is None:
        print(f"未传 --base，使用配置目标 {base}", file=sys.stderr)
    findings, ctx = check(body, root, base, args.head, args.enforce, args.post_merge)
    blocking = [f for f in findings if f["severity"] == "error"]
    if args.draft_key and not blocking:
        try:
            delta = submission_delta(root, ctx["base"], ctx["head"], body)
            if args.pr_url:
                save_pr(root, args.pr_url, ctx["head"], body, delta)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"PR 记录未写入：{exc}", file=sys.stderr)
            return 2
    markers = ctx.get("markers") or []
    result = {
        "schema": "groom-recheck/v1",
        "checked_at": now_iso(),
        "repo": str(root),
        "base": ctx.get("base"),
        "base_ref": base,
        "base_defaulted": args.base is None,
        "head": ctx.get("head"),
        "markers": markers,
        "marker": markers[0] if len(markers) == 1 else None,
        "findings": findings,
        "ok": not blocking,
        "advisory": args.advisory,
    }
    if args.json:
        print(dump_json(result))
    else:
        print(f"Groom 合入前复核：base {str(ctx.get('base'))[:12]} · head {str(ctx.get('head'))[:12]}")
        if not findings:
            print("  通过：没有过期评估或潜在并发撞车。")
        for f in findings:
            label = {"error": "✗", "warning": "⚠", "info": "·"}.get(f["severity"], "·")
            print(f"  {label} [{f['code']}] {f['message']}")
            for path in f.get("files") or []:
                print(f"      - {path}")
    if args.advisory:
        return 3 if any(f["code"].startswith("git-") for f in findings) else 0
    return 0 if not blocking else 2


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
