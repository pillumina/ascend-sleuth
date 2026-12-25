#!/usr/bin/env python3
# groom_answer.py —— 把本轮操作者的分类答疑写回评估，不另建人工授权
#
# 常规 new_pattern / variant / covered 由评估直接推进；只有语义歧义需要本命令。
# 答复会形成新的 assessment_id，并停用旧 submission；PR 审核才是正式入库授权点。
# 跳过不需要写状态：草稿留在 inbox，下轮继续。

import argparse
import sys
from pathlib import Path

from groom_common import (
    case_fingerprint, compute_assessment_id, draft_cases, dump_json, find_drafts,
    load_json, now_iso, rotate_submission, shared_inbox, stable_sha, update_assessment,
)
from _cli import main_entry

ACTIONS = ("new_pattern", "variant", "covered")
MERGE_ACTIONS = ("variant", "covered")


class AnswerError(RuntimeError):
    def __init__(self, message, exit_code=2):
        super().__init__(message)
        self.exit_code = exit_code


def _same_answer(assessment, action, candidate, by, note):
    return bool(
        assessment.get("answer_id")
        and assessment.get("proposed_novelty") == action
        and str(assessment.get("candidate_case") or "") == str(candidate or "")
        and str(assessment.get("answered_by") or "") == by
        and str(assessment.get("answer_note") or "") == (note or "")
    )


def apply_answer(doc, action, candidate, by, note):
    """在锁内拿到的最新 sidecar 上应用答复，返回 (文档, 是否变化)。"""
    if action not in ACTIONS:
        raise AnswerError(f"不支持的答疑动作：{action}")
    if action in MERGE_ACTIONS and not candidate:
        raise AnswerError(f"{action} 需要 candidate")
    if action == "new_pattern" and candidate:
        raise AnswerError("new_pattern 不使用 candidate")
    if not doc:
        raise AnswerError("没有找到评估状态；先跑 groom_record.py", 3)
    assessment = dict(doc.get("assessment") or {})
    if _same_answer(assessment, action, candidate, by, note):
        return doc, False

    provenance = dict(doc.get("provenance") or {})
    binding = doc.get("content_binding") or {}
    content_sha = str(binding.get("sha256") or "")
    previous_id = str(doc.get("assessment_id") or "")
    if not previous_id or not content_sha or not doc.get("draft_sha256"):
        raise AnswerError("评估缺 assessment_id、草稿指纹或内容指纹；先重跑 groom_record.py")
    if provenance.get("binding_ok") is False:
        raise AnswerError("评估的证据绑定失败；先重跑 groom_record.py，不能在坏绑定上答疑")

    previous = {
        "assessment_id": previous_id,
        "proposed_novelty": assessment.get("proposed_novelty"),
        "candidate_case": assessment.get("candidate_case"),
        "confidence": assessment.get("confidence"),
        "review_required": assessment.get("review_required"),
    }
    answer_id = stable_sha({
        "schema": "groom-answer-id/v1",
        "draft": doc.get("draft"),
        "base_assessment_id": previous_id,
        "action": action,
        "candidate_case": candidate,
        "answered_by": by,
        "note": note or "",
    })
    now = now_iso()
    assessment_id = compute_assessment_id(
        commit=provenance.get("compared_against_commit"),
        draft_key=str(doc.get("draft") or ""),
        draft_sha=doc.get("draft_sha256") or "",
        content_sha=content_sha,
        candidate_bindings=binding.get("candidate_bindings") or [],
        result_hashes=list(provenance.get("result_sha256") or []),
        reviewer_hashes=list(provenance.get("reviewer_sha256") or []) + [answer_id],
    )

    assessment.update({
        "proposed_novelty": action,
        "candidate_case": candidate,
        "confidence": "high",
        "review_required": False,
        "disposition": "ready",
        "rationale": (note or assessment.get("rationale") or "操作者已澄清分类"),
        "review_reasons": [],
        "answered_by": by,
        "answered_at": now,
        "answer_note": note or "",
        "answer_id": answer_id,
        "answer_previous": previous,
    })
    doc["assessment"] = assessment
    doc["assessment_id"] = assessment_id
    doc["assessed_at"] = now
    provenance["answer_sha256"] = answer_id
    provenance["recorded_at"] = now
    doc["provenance"] = provenance

    if provenance.get("snapshot_authoritative") is False:
        doc["review_state"] = "deferred"
        doc["promotion_gate"] = {"allowed": False, "blocked_reason": "stale-snapshot"}
    else:
        doc["review_state"] = "ready"
        doc["promotion_gate"] = {"allowed": True, "blocked_reason": None}

    human = doc.get("human_decision") or {}
    doc["human_decision_valid"] = bool(
        human
        and human.get("assessment_id") == assessment_id
        and human.get("content_sha256") == content_sha
    )
    rotate_submission(doc)
    history = list(doc.get("history") or [])
    history.append({
        "at": now,
        "event": "operator_answer",
        "action": action,
        "candidate_case": candidate,
        "answered_by": by,
        "answer_id": answer_id,
        "previous_assessment_id": previous_id,
        "assessment_id": assessment_id,
        "content_sha256": content_sha,
    })
    doc["history"] = history[-50:]
    return doc, True


def main():
    ap = argparse.ArgumentParser(description="把操作者的分类答疑写回 Groom 评估")
    ap.add_argument("--draft-key", required=True)
    ap.add_argument("--action", required=True, choices=ACTIONS)
    ap.add_argument("--candidate", default=None, help="variant / covered 时必填")
    ap.add_argument("--by", default="owner", help="本轮回答人")
    ap.add_argument("--note", default="", help="答案依据；不写额外授权说明")
    ap.add_argument("--snapshot", default=None, help="快照 meta（用于定位共享 inbox）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.action in MERGE_ACTIONS and not args.candidate:
        print(f"--action {args.action} 需要 --candidate", file=sys.stderr)
        return 2
    if args.action == "new_pattern" and args.candidate:
        print("new_pattern 不使用 --candidate", file=sys.stderr)
        return 2
    candidate = args.candidate if args.action in MERGE_ACTIONS else None
    if args.snapshot:
        meta = load_json(Path(args.snapshot))
        inbox = shared_inbox(Path(meta["repo"]))
    else:
        inbox = shared_inbox(Path.cwd())

    def _answer(doc):
        draft = next((d for d in find_drafts(inbox) if d.key == args.draft_key), None)
        if draft is None:
            raise AnswerError(f"inbox 里找不到草稿 {args.draft_key}", 3)
        try:
            cases = draft_cases(draft)
            if len(cases) != 1:
                raise AnswerError(
                    f"groom 草稿 cases 必须恰好 1 条（实际 {len(cases)} 条）；多条请拆分，空条请补齐")
            current = case_fingerprint(cases[0])
        except AnswerError:
            raise
        except Exception as exc:
            raise AnswerError(f"草稿读不出来（{exc}）") from exc
        if doc.get("draft_sha256") and current != doc.get("draft_sha256"):
            raise AnswerError("草稿在评估后被改过；先重跑 groom_record.py，旧评估不能答疑")
        updated, changed = apply_answer(doc, args.action, candidate, args.by, args.note)
        return updated if changed else None

    try:
        doc, changed = update_assessment(inbox, args.draft_key, _answer)
    except AnswerError as exc:
        print(str(exc), file=sys.stderr)
        return exc.exit_code
    assessment = doc.get("assessment") or {}
    payload = {
        "schema": "groom-answer/v1",
        "draft": args.draft_key,
        "changed": changed,
        "action": assessment.get("proposed_novelty"),
        "candidate_case": assessment.get("candidate_case"),
        "answer_id": assessment.get("answer_id"),
        "assessment_id": doc.get("assessment_id"),
        "gate": doc.get("promotion_gate") or {},
    }
    if args.json:
        print(dump_json(payload), end="")
    else:
        print(("已记录" if changed else "未变") + f"：{args.draft_key} → {payload['action']}"
              + (f"（{payload['candidate_case']}）" if payload["candidate_case"] else ""))
        if payload["gate"].get("blocked_reason"):
            print(f"升格仍被阻塞：{payload['gate']['blocked_reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
