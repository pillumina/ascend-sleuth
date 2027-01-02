#!/usr/bin/env python3
# groom_decide.py —— 记录**人**的决定（与 agent 建议分家）
#
# Agent 的评估只是建议。升格 / 合并 / 覆盖 / 延后由人决定，本脚本是那个决定的唯一写入口。
# 它做三件事：
#   1. 只改 sidecar 的 `human_decision`，不动草稿、不动 case、不动 agent 的 assessment；
#   2. 把决定绑到**它当时看到的知识 commit**（applies_to_commit）——知识前进后能判过期；
#   3. 原子写 + 幂等（同一决定重复执行不产生新历史行）。
#
# 用法：
#   python3 scripts/groom_decide.py --draft-key <key> --decision covered --candidate CASE-001 --by <name> --note "同一根因"
#   python3 scripts/groom_decide.py --draft-key <key> --decision new_pattern --by <name>
#   python3 scripts/groom_decide.py --draft-key <key> --decision defer --by <name> --note "等现场补证据"
#
# 退出码：0 = 已记录（或未变）；2 = 参数/状态不允许；3 = 找不到评估。

import argparse
import sys
from pathlib import Path

from groom_causality import EVIDENCE_CHANGED, PROMOTING, promotion_issue
from groom_common import (
    VALID_HUMAN_DECISIONS, case_fingerprint, draft_cases, find_drafts, load_assessment,
    load_json, now_iso, repo_root, shared_inbox, write_assessment,
)
from _cli import main_entry

MERGE_DECISIONS = ("covered", "variant")


def apply_decision(doc, decision, candidate, by, note, *, recommendation=None, override_reason=""):
    a = doc.get("assessment") or {}
    existing = doc.get("human_decision") or {}
    now = now_iso()
    assessment_id = doc.get("assessment_id")
    content_sha = (doc.get("content_binding") or {}).get("sha256")
    proposed = a.get("proposed_novelty")
    shown = recommendation or {"decision": proposed, "candidate_case": a.get("candidate_case")}
    choice = shown["decision"]
    overrides = bool(choice) and not (
        ("covered" if choice == "duplicate" else choice) == decision
        and str(shown.get("candidate_case") or "") == str(candidate or "")
    )
    if not overrides:
        override_reason = ""
    same_recommendation = (existing.get("recommendation") == recommendation
                           and existing.get("override_reason", "") == override_reason)
    if (doc.get("human_decision_valid") and existing.get("decision") == decision
            and str(existing.get("candidate_case") or "") == str(candidate or "")
            and existing.get("assessment_id") == assessment_id
            and (not recommendation or same_recommendation)):
        return doc, False
    history = list(doc.get("human_decision_history") or [])
    if existing:
        history.append(existing)
    doc["human_decision_history"] = history[-20:]
    doc["human_decision"] = {
        "decision": decision,
        "candidate_case": candidate,
        "by": by,
        "decided_at": now,
        "note": note or "",
        "applies_to_commit": (doc.get("provenance") or {}).get("compared_against_commit"),
        "assessment_id": assessment_id,
        "content_sha256": content_sha,
        "agent_proposal": {
            "proposed_novelty": proposed,
            "candidate_case": a.get("candidate_case"),
            "confidence": a.get("confidence"),
            "review_required": a.get("review_required"),
        },
        "overrides_agent": overrides,
    }
    if recommendation:
        doc["human_decision"]["recommendation"] = recommendation
        if overrides and override_reason:
            doc["human_decision"]["override_reason"] = override_reason
    doc["human_decision_valid"] = bool(assessment_id and content_sha)
    doc["review_state"] = "decided"
    gate = {"allowed": True, "blocked_reason": None}
    prov = doc.get("provenance") or {}
    if not prov.get("snapshot_authoritative") or prov.get("snapshot_fresh") is False:
        gate = {"allowed": False, "blocked_reason": "stale-snapshot"}
    elif not doc["human_decision_valid"]:
        gate = {"allowed": False, "blocked_reason": "unbound-assessment"}
    elif decision == "reject":
        gate = {"allowed": False, "blocked_reason": "human-rejected"}
    elif decision == "defer":
        gate = {"allowed": False, "blocked_reason": "deferred"}
    doc["promotion_gate"] = gate
    history = list(doc.get("history") or [])
    history.append({
        "at": now,
        "event": "human_decision",
        "decision": decision,
        "candidate_case": candidate,
        "by": by,
        "overrides_agent": overrides,
        "applies_to_commit": doc["human_decision"]["applies_to_commit"],
        "assessment_id": assessment_id,
        "content_sha256": content_sha,
    })
    doc["history"] = history[-50:]
    return doc, True


def main():
    ap = argparse.ArgumentParser(description="记录 Groom 的人决定（agent 建议与之分家）")
    ap.add_argument("--draft-key", required=True)
    ap.add_argument("--decision", required=True, choices=VALID_HUMAN_DECISIONS)
    ap.add_argument("--candidate", default=None, help="variant / covered 时必填")
    ap.add_argument("--by", default="owner", help="决定人（写自己名字）")
    ap.add_argument("--note", default="", help="为什么这样定（半年后还看得懂）")
    ap.add_argument("--recommended", choices=(*VALID_HUMAN_DECISIONS, "duplicate"),
                    help="用户看到的原推荐，可与技术分类不同")
    ap.add_argument("--recommended-candidate", help="原推荐指向的已有案例")
    ap.add_argument("--recommendation-reason", help="可写入审核简报的原推荐理由")
    ap.add_argument("--override-reason", help="用户明确给出且可公开的改判理由")
    ap.add_argument("--snapshot", default=None, help="快照 meta（用于定位共享 inbox）")
    ap.add_argument("--allow-unassessed", action="store_true",
                    help="没有 agent 评估也允许记录决定（人工独立判断时）")
    args = ap.parse_args()
    recommendation = None
    if args.recommended:
        target = (args.recommended_candidate or "").strip() or None
        reason = (args.recommendation_reason or "").strip()
        if not reason:
            ap.error("--recommended 需要 --recommendation-reason")
        if (args.recommended in (*MERGE_DECISIONS, "duplicate")) != bool(target):
            ap.error("仅推荐重复、覆盖或变体时必须提供 --recommended-candidate")
        recommendation = {"decision": args.recommended, "candidate_case": target, "reason": reason}
    elif args.recommended_candidate or args.recommendation_reason or args.override_reason:
        ap.error("记录推荐目标、理由或改判依据需要 --recommended")

    if args.snapshot:
        meta = load_json(Path(args.snapshot))
        root = Path(meta["repo"])
    else:
        root = repo_root(Path.cwd())
    inbox = shared_inbox(root)

    if args.decision in MERGE_DECISIONS and not args.candidate:
        print(f"--decision {args.decision} 需要 --candidate（指向哪条现有 case）", file=sys.stderr)
        return 2

    try:
        doc = load_assessment(inbox, args.draft_key)
    except Exception as exc:
        print(f"{args.draft_key} 的评估状态解析失败（{exc}）——先跑 groom_record.py 重建，"
              f"或人工检查 {inbox / '.groom' / 'assessments'} 下的文件", file=sys.stderr)
        return 3
    if not doc:
        if not args.allow_unassessed:
            print(f"没有找到 {args.draft_key} 的评估状态——先跑 groom_record.py；"
                  f"确属人工独立判断再加 --allow-unassessed", file=sys.stderr)
            return 3
        doc = {
            "schema": "groom-assessment/v1",
            "draft": args.draft_key,
            "assessment_id": None,
            "content_binding": {"sha256": None},
            "assessment": {
                "proposed_novelty": None, "candidate_case": None, "confidence": None,
                "review_required": True, "rationale": "未运行 agent 比对",
            },
            "history": [],
        }
    if doc.get("assessment_id") and args.decision in ("new_pattern", "variant", "covered"):
        from groom_status import _configured_target, _fallback_target, status_rows
        target = _configured_target(root) or {}
        rows = status_rows(root, _fallback_target(root)[0], inbox, draft_keys={args.draft_key},
                           configured_target_ref=target.get("ref"))
        if not doc.get("draft_sha256") or (doc.get("assessment") or {}).get("proposed_novelty") == "ambiguous":
            print(f"{args.draft_key} 缺少草稿指纹或具体建议，请重评", file=sys.stderr)
            return 3
        if not rows or (rows[0]["stale"] and not rows[0]["needs_reapproval"]):
            reasons = rows[0]["stale_reasons"] if rows else ["找不到草稿"]
            print(f"{args.draft_key} 不能批准：" + "；".join(reasons), file=sys.stderr)
            return 3
    if not args.allow_unassessed and not doc.get("assessment_id"):
        print(f"{args.draft_key} 的评估没有 assessment_id——先重跑 groom_record.py；"
              f"旧格式不能作为 PR 授权", file=sys.stderr)
        return 3

    # 人的决定必须绑在**当前草稿内容**上；评估之后草稿被改过就不允许写批准。
    draft = next((d for d in find_drafts(inbox) if d.key == args.draft_key), None)
    if draft is None:
        if not args.allow_unassessed:
            print(f"inbox 里找不到草稿 {args.draft_key}——不能把批准绑到不存在的草稿", file=sys.stderr)
            return 3
    else:
        try:
            cases = draft_cases(draft)
            current = case_fingerprint(cases[0]) if cases else None
        except Exception as exc:
            print(f"草稿读不出来（{exc}）", file=sys.stderr)
            return 3
        if doc.get("draft_sha256") and current != doc.get("draft_sha256"):
            print(f"{args.draft_key} 的草稿在评估后被改过——先重跑 groom，"
                  f"旧评估不能批准新内容", file=sys.stderr)
            return 3
    if args.decision in PROMOTING:
        issue = (promotion_issue(doc, draft.case_path, cases[0], deciding=True) if draft and cases
                 else "找不到可审核的草稿")
        if issue == EVIDENCE_CHANGED:
            print(issue, file=sys.stderr)
            return 3
        if issue:
            assessment = doc.get("assessment") or {}
            retry = ("请修正审核引文后重新记录" if assessment.get("quote_issues") and not assessment.get("causal_issues")
                     else "请补证后重跑 groom")
            print(f"不能新增或替换案例：{issue}。{retry}，或暂缓、拒绝。", file=sys.stderr)
            return 3
    new_doc, changed = apply_decision(doc, args.decision, args.candidate, args.by, args.note,
                                      recommendation=recommendation,
                                      override_reason=(args.override_reason or "").strip())
    if not changed:
        print(f"未变：{args.draft_key} 已是 {args.decision}"
              + (f"（{args.candidate}）" if args.candidate else ""))
        return 0
    path = write_assessment(inbox, args.draft_key, new_doc)
    print(f"已记录：{args.draft_key} → {args.decision}"
          + (f"（{args.candidate}）" if args.candidate else ""))
    if new_doc["human_decision"].get("overrides_agent"):
        print(f"  已记录改判，原建议为 {recommendation or new_doc['human_decision']['agent_proposal']}")
    if (new_doc.get("promotion_gate") or {}).get("blocked_reason"):
        print(f"  升格仍被阻塞：{new_doc['promotion_gate']['blocked_reason']}")
    print(f"  状态文件：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
