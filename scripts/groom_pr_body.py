#!/usr/bin/env python3
"""按本地提交绑定规划 Groom 批次并生成精简 PR 正文。"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from _cli import main_entry
from groom_common import dump_json, load_assessment, normalize_commit, repo_root, shared_inbox, short_sha
from groom_recheck import GitReadError, review_diff
from groom_common import LOCAL_POSTMORTEMS, legacy_decision_matches

NEW_PATTERN_CAP = 15
COUNT_MODES = ("codepoints", "utf16", "utf8")
ACTION_LABELS = {
    "new_pattern": "新增 Case",
    "variant": "修改变体",
}
RISK_LABELS = {
    "common-authority": "common 权威记录",
    "new-namespace": "新框架命名空间",
    "expected": "expected 变更",
    "fix_on_mismatch": "fix_on_mismatch 变更",
    "compat": "compat 区间变更",
    "score_override": "score_override 变更",
    "trace-cosign": "未闭环来源的双签例外",
}


def text_length(text: str, mode: str = "codepoints") -> int:
    """按调用方选择的平台口径计数，包含模板与换行。"""
    if mode == "codepoints":
        return len(text)
    if mode == "utf16":
        return len(text.encode("utf-16-le")) // 2
    if mode == "utf8":
        return len(text.encode("utf-8"))
    raise ValueError(f"未知计数口径：{mode}")


def plan_pr_batches(records: list[dict], new_cap: int = NEW_PATTERN_CAP) -> list[list[dict]]:
    """只为新增和更新案例分批。仅复盘的旧提交绑定也不生成新 PR。"""
    if not 1 <= new_cap <= NEW_PATTERN_CAP:
        raise ValueError(f"新增批次上限必须在 1..{NEW_PATTERN_CAP}")
    groups = {action: [] for action in ACTION_LABELS}
    for record in records:
        action = str(record.get("action") or record.get("decision") or "")
        if action in LOCAL_POSTMORTEMS:
            continue
        if action not in groups:
            raise ValueError(f"{record.get('draft') or '<未知草稿>'} 的动作不可提交：{action or '空'}")
        groups[action].append(record)
    batches = []
    for action in groups:
        rows = sorted(groups[action], key=lambda row: str(row.get("draft") or ""))
        if action == "new_pattern":
            batches.extend(rows[i:i + new_cap] for i in range(0, len(rows), new_cap))
        elif rows:
            batches.append(rows)
    return batches


def _action_summary(records: list[dict]) -> str:
    counts = {action: 0 for action in ACTION_LABELS}
    for record in records:
        action = str(record.get("action") or record.get("decision") or "")
        counts[action] += 1
    return "、".join(f"{ACTION_LABELS[a]} {counts[a]} 份" for a in ACTION_LABELS if counts[a])


def _risk_summary(records: list[dict]) -> str:
    flags = sorted({flag for record in records
                    for flag in (record.get("risk_flags")
                                 or (record.get("validation") or {}).get("risk_flags") or [])})
    if not flags:
        return "自动检查未标记双签项；reviewer 仍按现有高风险条款复核"
    labels = [RISK_LABELS.get(flag, flag) for flag in flags]
    return f"{len(flags)} 类：{'、'.join(labels)}"


def _short_list(values, limit=2):
    values = sorted({str(value) for value in values if value})
    shown = values[:limit]
    text = "、".join(short_sha(value) for value in shown)
    if len(values) > len(shown):
        text += f" 等 {len(values)} 个"
    return text or "未记录"


def render_pr_body(records: list[dict], target_ref: str, *, ambiguous: int = 0,
                   deferred: int = 0, duplicate_note: str = "") -> str:
    """生成 verify_pr_body 要求的四节；正文不列逐稿 Case ID 或机器 marker。"""
    if not records:
        raise ValueError("没有可生成正文的提交记录")
    if any((r.get("action") or r.get("decision")) in LOCAL_POSTMORTEMS for r in records):
        raise ValueError("复盘仅保留在本地，不生成 PR 正文")
    action_summary = _action_summary(records)
    snapshots = _short_list((record.get("assessed_commit") for record in records))
    heads = _short_list((record.get("head_commit") or record.get("head") for record in records))
    validated = sum(1 for record in records if record.get("validation"))
    duplicate = " ".join(str(duplicate_note or "").split())
    if len(duplicate) > 240:
        duplicate = duplicate[:238] + "……"
    lines = [
        "## 背景与动机",
        "",
        f"- 触发：Groom 完成 {len(records)} 份草稿的本地复核。",
        "- 不做的代价：同类问题仍需重复诊断，已验证结论只留在本机。",
        f"- 做完的变化：{action_summary}，由 PR 审核决定是否入库。",
        "",
        "## 初筛结论",
        "",
        f"- 分类与数量：{action_summary}。",
        f"- 评估快照：{snapshots}；目标分支：{target_ref}。",
        f"- 风险与双签：{_risk_summary(records)}。",
        f"- 仍待回答 {ambiguous} 份，暂留 {deferred} 份。",
    ]
    if duplicate:
        lines.append(f"- 潜在重复：{duplicate}")
    lines += [
        "",
        "## 脱敏自查",
        "",
        "- [ ] reviewer 确认日志不含内网 IP、密钥、token、客户名",
        "- [ ] reviewer 确认集群规模与拓扑只保留诊断所需信息",
        "- [ ] reviewer 确认无法脱敏的字段已移入私有仓并注明",
        "",
        "## 完整性",
        "",
        f"- [x] 自动扫描：Case 结构与升格闸门已记录 {validated} 份；提交绑定 {len(records)} 份",
        f"- [x] 本地复核：目标 {target_ref}；提交头 {heads}",
        "- [ ] reviewer 复核内容差异、潜在重复与留队原因",
        "- [ ] reviewer 复核高风险条款、双签与回退路径",
        "- [ ] reviewer 确认生成物不随本 PR 提交，索引由主干流程重建",
        "",
    ]
    return "\n".join(lines)


def fit_pr_batches(records: list[dict], target_ref: str, *, max_chars=None,
                   count_mode="codepoints", new_cap=NEW_PATTERN_CAP, ambiguous=0,
                   deferred=0, duplicate_note="") -> list[dict]:
    """默认只按动作和条数分批。仅在调用方明确指定时按长度拆批。"""
    if max_chars is not None and max_chars < 1:
        raise ValueError("自定义正文上限必须为正数")
    fitted = []

    def _fit(rows):
        body = render_pr_body(rows, target_ref, ambiguous=ambiguous, deferred=deferred,
                              duplicate_note=duplicate_note)
        size = text_length(body, count_mode)
        if max_chars is None or size <= max_chars:
            fitted.append({"action": rows[0].get("action") or rows[0].get("decision"),
                           "drafts": [row.get("draft") for row in rows],
                           "submission_ids": [row.get("submission_id") for row in rows],
                           "body": body, "char_count": size})
            return
        if len(rows) == 1:
            raise ValueError(f"{rows[0].get('draft')} 的单条正文为 {size}，超过 {max_chars}；"
                             "请压缩补充说明，不删风险与复核信息")
        middle = len(rows) // 2
        _fit(rows[:middle])
        _fit(rows[middle:])

    for batch in plan_pr_batches(records, new_cap=new_cap):
        _fit(batch)
    return fitted


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", default=None)
    ap.add_argument("--draft-key", action="append", required=True)
    ap.add_argument("--target-ref", required=True)
    ap.add_argument("--new-cap", type=int, default=NEW_PATTERN_CAP)
    ap.add_argument("--max-chars", type=int, help="可选，默认不限制正文长度")
    ap.add_argument("--count-mode", choices=COUNT_MODES, default="codepoints",
                    help="按目标平台的实际口径选择；默认 Python Unicode 代码点")
    ap.add_argument("--pending-questions", "--ambiguous", type=int, default=0,
                    help="仍需用户回答的草稿数量，旧参数 --ambiguous 继续可用")
    ap.add_argument("--deferred", type=int, default=0)
    ap.add_argument("--duplicate-note", default="")
    ap.add_argument("--output-dir", default=None, help="可选：写 batch-NN.md 与 plan.json")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    root = repo_root(Path(args.repo).resolve() if args.repo else Path.cwd())
    inbox = shared_inbox(root)
    records, errors = [], []
    checked = {}
    target = normalize_commit(root, args.target_ref)
    for key in dict.fromkeys(args.draft_key):
        try:
            doc = load_assessment(inbox, key)
        except Exception as exc:
            errors.append({"draft": key, "reason": f"评估读不出：{exc}"})
            continue
        if doc and not legacy_decision_matches(doc):
            errors.append({"draft": key, "reason": "旧决定与当前评估或目标不一致，请重新核对"})
            continue
        record = (doc or {}).get("submission") or {}
        local_only = ((doc or {}).get("assessment") or {}).get("proposed_novelty") in LOCAL_POSTMORTEMS
        if local_only and not record:
            continue
        if not record or record.get("draft") != key or not record.get("submission_id"):
            errors.append({"draft": key, "reason": "缺 submission；先通过 groom_recheck 并写提交绑定"})
            continue
        # 旧版本的提交绑定可能只改了空行。同一提交范围只检查一次，避免漏掉夹带的空改动。
        base, head = record.get("base_commit"), record.get("head_commit")
        if not target:
            errors.append({"draft": key, "reason": f"找不到目标 {args.target_ref}，请先 fetch 或核对分支名"})
            continue
        if not all(re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", str(sha)) for sha in (base, head)):
            errors.append({"draft": key, "reason": "提交绑定缺少有效的 base 或 head，请重新复核"})
            continue
        if (base, head) not in checked:
            try:
                cases, postmortems, issues = review_diff(root, base, head, target=target)
                paths = {c["path"] for c in cases}
                reason = "、".join(f"{p} {msg}" for p, msg in issues.items())
                if postmortems and not reason:
                    reason = "提交含本地复盘，请移除复盘后重新复核"
            except GitReadError as exc:
                paths, reason = set(), str(exc)
            checked[base, head] = paths, reason
        paths, reason = checked[base, head]
        if local_only or (record.get("action") or record.get("decision")) in LOCAL_POSTMORTEMS:
            reason = reason or "复盘仅保留在本地，不生成 PR 正文"
        if reason or record.get("target_path") not in paths:
            errors.append({"draft": key, "reason": reason or "目标文件没有变更，请重新复核"})
            continue
        records.append(record)
    try:
        batches = fit_pr_batches(
            records, args.target_ref, max_chars=args.max_chars, count_mode=args.count_mode,
            new_cap=args.new_cap, ambiguous=max(0, args.pending_questions),
            deferred=max(0, args.deferred), duplicate_note=args.duplicate_note)
    except ValueError as exc:
        errors.append({"draft": "", "reason": str(exc)})
        batches = []
    result = {
        "schema": "groom-pr-plan/v1", "ok": not errors, "target_ref": args.target_ref,
        "count_mode": args.count_mode, "max_chars": args.max_chars,
        "batches": batches, "errors": errors,
    }
    if args.output_dir:
        out = Path(args.output_dir)
        out.mkdir(parents=True, exist_ok=True)
        for index, batch in enumerate(batches, 1):
            # 保持 LF，避免 Windows 自动转换换行后超过计数上限。
            (out / f"batch-{index:02d}.md").write_bytes(batch["body"].encode("utf-8"))
        (out / "plan.json").write_text(dump_json(result), encoding="utf-8")
    if args.json or not args.output_dir:
        print(dump_json(result))
    else:
        for index, batch in enumerate(batches, 1):
            print(f"batch-{index:02d}.md：{len(batch['drafts'])} 份，{batch['char_count']} 字")
        for error in errors:
            print(f"{error['draft'] or '批次'}：{error['reason']}", file=sys.stderr)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
