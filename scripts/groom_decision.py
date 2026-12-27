"""草稿的最终处理建议。Agent 判断证据含义，脚本校验依据是否齐全、动作能否执行。"""

from groom_common import LOCAL_POSTMORTEMS, assessment_action

ACTIONS = ("skip", "variant", "new_pattern", "postmortem_only")
# 旧 covered/duplicate 也只产复盘。已有 PR 的收尾仍按原提交绑定处理。
LABELS = {
    "skip": "本地跳过",
    "variant": "更新已有案例",
    "new_pattern": "新增案例",
    "postmortem_only": "只写复盘，保留在本地",
}
# 每项只保存会影响处理的依据。不能从相似度、置信度或候选数量推断这些事实。
REQUIRED = {
    "variant": ("same_cause", "increment", "distinguish"),
    "new_pattern": ("independent_cause", "distinguish"),
    "postmortem_only": ("increment",),
    "skip": (),
}


def legacy_override_reason(doc):
    """旧工作单把人工改判另存。不能直接复用已被操作者更正的原建议。"""
    assessment = doc.get("assessment") or {}
    human = doc.get("human_decision") or {}
    if "disposition" in assessment or not human or not doc.get("human_decision_valid"):
        return ""
    if (human.get("decision") != assessment_action(doc)
            or (human.get("candidate_case") or "") != (assessment.get("candidate_case") or "")):
        return "旧记录中操作者改过动作或目标，先核对改判依据，再只对这份草稿用 --refresh 重评"
    return ""


def decision_errors(final, candidates):
    if not isinstance(final, dict):
        return ["final_decision 必须是对象"]
    errors = []
    action = final.get("action")
    if "action" not in final or (action is not None and action not in ACTIONS):
        return ["final_decision.action 非法"]
    candidate = final.get("candidate_case")
    if candidate is not None:
        if action not in ("variant", "skip"):
            errors.append("只有更新或已覆盖的草稿可以指定候选")
        if not isinstance(candidate, str) or not candidate.strip() or candidate not in candidates:
            errors.append("candidate_case 必须来自工作单")
    elif action == "variant":
        errors.append("更新已有案例必须指定 candidate_case")

    required = {"reason", *REQUIRED.get(action, ())}
    if action == "skip" and candidate:
        required.add("same_cause")
    if action is None:
        required.add("missing_evidence")
    if not isinstance(final.get("needs_human"), bool):
        errors.append("needs_human 必须是布尔值")
    if final.get("needs_human"):
        required.update(("question", "impact"))
    elif final.get("question"):
        errors.append("无需回答时不要填写 question")
    # 非交互时也可以说明歧义怎样限制建议，例如只能记录排除实验。
    if final.get("impact"):
        required.add("impact")
    for field in sorted(required):
        if not isinstance(final.get(field), str) or not final[field].strip():
            errors.append(f"final_decision 缺少 {field}")
    for field in ("same_cause", "independent_cause", "increment", "distinguish", "missing_evidence"):
        if field not in required and final.get(field):
            errors.append(f"{field} 与本次动作不符")
    return errors


def assessment_for(final, authoritative=True):
    """未回答时保留建议，但禁止提交。缺材料和无增量有不同的后续处理。"""
    action = final["action"]
    question = (final.get("question") or "").strip()
    impact = (final.get("impact") or "").strip()
    missing = (final.get("missing_evidence") or "").strip()
    if not authoritative:
        disposition = "deferred"
    elif final["needs_human"]:
        disposition = "question"
    elif action is None:
        disposition = "deferred"
    elif action == "skip":
        disposition = "skipped"
    elif action in LOCAL_POSTMORTEMS:
        disposition = "local_only"
    else:
        disposition = "ready"
    return {
        "proposed_novelty": action,
        "candidate_case": final.get("candidate_case"),
        "confidence": "high" if disposition in ("ready", "skipped", "local_only") else "low",
        "review_required": disposition == "question",
        "disposition": disposition,
        "rationale": final["reason"].strip(),
        "review_reasons": [s for s in (question, impact, missing) if s],
        "review_response": final.get("review_response") or "",
        "question": question,
        "ambiguous": bool(impact),
        "impact": impact,
        "missing_evidence": missing,
        "basis": {name: final[name].strip() for name in
                  ("same_cause", "independent_cause", "increment", "distinguish") if final.get(name)},
        "alternatives": [],
    }
