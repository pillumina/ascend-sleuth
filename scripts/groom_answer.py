#!/usr/bin/env python3
# groom_answer.py —— 把本轮操作者的分类答疑写回评估，不另建人工授权
#
# 只处理本轮的具体问题。操作者提供事实，Agent 负责重新核对动作与依据。
# 答复会形成新的 assessment_id，并停用旧 submission；PR 审核才是正式入库授权点。
# --wait 表示暂缺材料；skip 表示已核实没有增量。

import argparse
import sys
from pathlib import Path

from groom_common import (
    source_changed, case_fingerprint, compute_assessment_id, draft_cases, dump_json, find_drafts,
    load_json, now_iso, rotate_submission, shared_inbox, stable_sha, update_assessment,
)
from groom_decision import ACTIONS, LABELS, assessment_for, decision_errors
from _cli import main_entry

LEGACY_ACTIONS = ("new_pattern", "variant", "covered")
MERGE_ACTIONS = ("variant", "covered")


class AnswerError(RuntimeError):
    def __init__(self, message, exit_code=2):
        super().__init__(message)
        self.exit_code = exit_code


def apply_answer(doc, action, candidate, by, note, *, expected_id=None, basis=None):
    """在锁内处理与所展示问题绑定的答复。重复提交同一份答复不改状态。"""
    if not doc:
        raise AnswerError("没有找到评估状态，先跑 groom_record.py", 3)
    assessment = dict(doc.get("assessment") or {})
    provenance = dict(doc.get("provenance") or {})
    binding = doc.get("content_binding") or {}
    content_sha = str(binding.get("sha256") or "")
    previous_id = str(doc.get("assessment_id") or "")
    if not previous_id or not content_sha or not doc.get("draft_sha256"):
        raise AnswerError("评估缺少版本或内容指纹，请重新评估")
    if provenance.get("binding_ok") is False:
        raise AnswerError("评估的证据绑定失败，不能答疑")
    if action in MERGE_ACTIONS and not candidate:
        raise AnswerError(f"{action} 需要 --candidate")
    if candidate and candidate not in (provenance.get("candidates") or []):
        raise AnswerError("候选必须来自本次工作单")
    request = {"action": action, "candidate": candidate, "by": by, "note": note,
               "basis": basis or {}, "assessment_id": expected_id}
    if assessment.get("answer_request") == request:
        return doc, False
    if expected_id and expected_id != previous_id:
        raise AnswerError("提问后评估已更新，先查看当前问题")
    if (assessment.get("disposition") != "question"
            or (doc.get("promotion_gate") or {}).get("blocked_reason") != "pending-human-review"):
        raise AnswerError("本项没有待回答的问题，不能用答疑绕过评估")
    if "basis" in assessment:
        if not expected_id or not note.strip():
            raise AnswerError("请带上提问时的 --assessment-id 和本次答复 --note")
        if action in ("accept", "wait") and (candidate or basis):
            raise AnswerError("接受建议或等待材料时不能改写候选或依据")
        if action == "accept":
            action = assessment.get("proposed_novelty")
            if not action:
                raise AnswerError("本项没有可直接采用的建议，请补充事实或等待材料")
            candidate = assessment.get("candidate_case")
            basis = assessment.get("basis")
        if action == "wait":
            final = {"action": None, "missing_evidence": assessment.get("question"),
                     "reason": note, "needs_human": False}
        else:
            final = {**(basis or {}), "action": action, "candidate_case": candidate,
                     "reason": assessment["rationale"] if request["action"] == "accept" else note,
                     "needs_human": False}
        errors = decision_errors(final, provenance.get("candidates") or [])
        if errors:
            raise AnswerError("，".join(errors))
        resolved = assessment_for(final, provenance.get("snapshot_authoritative", True))
    else:
        if action not in LEGACY_ACTIONS or (candidate and action not in MERGE_ACTIONS):
            raise AnswerError("旧评估只支持原有动作，使用新动作请重新评估")
        resolved = {"proposed_novelty": action, "candidate_case": candidate,
                    "confidence": "high", "review_required": False, "disposition": "ready",
                    "rationale": note or assessment.get("rationale") or "操作者已澄清分类",
                    "review_reasons": [], "question": ""}

    previous = {
        "assessment_id": previous_id,
        "proposed_novelty": assessment.get("proposed_novelty"),
        "candidate_case": assessment.get("candidate_case"),
        "confidence": assessment.get("confidence"),
        "review_required": assessment.get("review_required"),
        "question": assessment.get("question"),
        "impact": assessment.get("impact"),
        "rationale": assessment.get("rationale"),
        "basis": assessment.get("basis"),
    }
    answer_id = stable_sha({
        "schema": "groom-answer-id/v1",
        "request": request,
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

    assessment.update(resolved)
    assessment.update({
        "answer_request": request,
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
    elif assessment["disposition"] in ("skipped", "deferred", "local_only"):
        doc["review_state"] = assessment["disposition"]
        block = {"skipped": "no-increment", "deferred": "evidence-insufficient",
                 "local_only": "local-only"}[doc["review_state"]]
        doc["promotion_gate"] = {"allowed": False, "blocked_reason": block}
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
    choice = ap.add_mutually_exclusive_group(required=True)
    choice.add_argument("--action", choices=(*ACTIONS, "covered"))
    choice.add_argument("--accept", dest="action", action="store_const", const="accept",
                        help="按已经有依据的建议处理")
    choice.add_argument("--wait", dest="action", action="store_const", const="wait",
                        help="暂时没有材料，保留缺口并停止追问")
    ap.add_argument("--assessment-id", help="提问时的评估编号")
    ap.add_argument("--same-cause", help="本次现场确认与候选同因的证据")
    ap.add_argument("--independent-cause", help="独立根因的证据")
    ap.add_argument("--increment", help="可复用的增量")
    ap.add_argument("--distinguish", help="操作前如何区分")
    ap.add_argument("--candidate", default=None, help="更新或已覆盖时指定工作单里的案例编号")
    ap.add_argument("--by", default="owner", help="本轮回答人")
    ap.add_argument("--note", default="", help="答案依据；不写额外授权说明")
    ap.add_argument("--snapshot", default=None, help="快照 meta（用于定位共享 inbox）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    basis = {k: v for k, v in vars(args).items()
             if k in ("same_cause", "independent_cause", "increment", "distinguish") and v}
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
            if source_changed(draft, doc):
                raise AnswerError("原始草稿或配套复盘在评估后被改过，先重评这一项")
        except AnswerError:
            raise
        except Exception as exc:
            raise AnswerError(f"草稿读不出来（{exc}）") from exc
        if doc.get("draft_sha256") and current != doc.get("draft_sha256"):
            raise AnswerError("草稿在评估后被改过；先重跑 groom_record.py，旧评估不能答疑")
        if draft.layout == "markdown" and args.action in ("variant", "new_pattern"):
            raise AnswerError("先补案例草稿并重新评估，不能直接将复盘升为案例")
        updated, changed = apply_answer(doc, args.action, args.candidate, args.by, args.note,
                                        expected_id=args.assessment_id, basis=basis)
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
        "disposition": assessment.get("disposition"),
        "candidate_case": assessment.get("candidate_case"),
        "answer_id": assessment.get("answer_id"),
        "assessment_id": doc.get("assessment_id"),
        "gate": doc.get("promotion_gate") or {},
    }
    if args.json:
        print(dump_json(payload), end="")
    else:
        action = payload["action"]
        label = LABELS.get(action, action or "暂留草稿，等材料变化")
        print(("已记录" if changed else "未变") + f" {args.draft_key} → {label}"
              + (f"（{payload['candidate_case']}）" if payload["candidate_case"] else ""))
        if payload["gate"].get("blocked_reason") not in (None, "no-increment", "evidence-insufficient", "local-only"):
            print(f"升格仍被阻塞：{payload['gate']['blocked_reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
