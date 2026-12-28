#!/usr/bin/env python3
# groom_record.py —— 核对结果与证据绑定，写入本地评估状态。
#
# 新结果用 final_decision 表达一份草稿的建议，身份、候选清单或依据有误就暂停该项。
# 旧 comparisons 仍按候选证据与复核意见保守聚合。已有 human_decision 只作历史保留。
#   - **provenance**：记录 compared_against_commit、候选清单、agent id、索引状态、是否权威。
#
# 子 agent 不写任何 Case 文件、不升格、不合并——它们只返回 JSON，本脚本只写本地 sidecar。
#
# 用法：
#   python3 scripts/groom_record.py --snapshot snapshot.json --work-orders work.json --results-dir results/
#   python3 scripts/groom_record.py ... --json
#   python3 scripts/groom_record.py --pr-marker --draft-key <key>
#
# 退出码：0 = 记录完成（可以含 review_required）；2 = 工作单/快照不可用；3 = 无有效结果。

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import yaml

from groom_common import (
    SCHEMA_ASSESSMENT, VALID_AXIS_VERDICTS, VALID_AXES, VALID_CLASSIFICATIONS,
    VALID_CONFIDENCE, CANONICAL_CONTENT_FIELDS, assessment_path, canonical_content_sha,
    case_fingerprint, compute_assessment_id, dump_json, load_assessment,
    load_json, load_yaml, now_iso, rotate_submission, shared_inbox, update_assessment,
    SCHEMA_WORK_ORDER, Draft, read_postmortem, source_changed, work_order_id,
)
from groom_decision import LABELS, LOCAL_POSTMORTEMS, assessment_for, decision_errors
from _cli import main_entry

MERGE_CLASSES = ("duplicate", "covered")
MAX_RATIONALE = 4000


def apply_evidence_guard(comparisons):
    """用 agent 自己给出的证据轴，拦住与分类自相矛盾的结论。

    这不是第二个语义比较器：它只读 `evidence` 里已经写下的 same/different/unknown。
    规则（保守方向）：
      - 判 duplicate/covered，但 root_cause 或 mechanism 不是 same → 降为 ambiguous；
      - 根因/机制相同、但 fix 明确不同 → 降为 variant（是修复补充/变体，不是同一条）；
      - 旧 variant 至少要求同因、同机制，不能因同一症状或证据不明就修改旧案例。
    没有 evidence 轴（None/缺字段）不视为 same——合并结论必须有证据。
    """
    reasons = []
    for c in comparisons:
        cls = c.get("_classification")
        ev = c.get("evidence") if isinstance(c.get("evidence"), dict) else {}
        root = str(ev.get("root_cause") or "unknown")
        mech = str(ev.get("mechanism") or "unknown")
        fix = str(ev.get("fix") or "unknown")
        before = cls
        if cls in MERGE_CLASSES:
            if root != "same" or mech != "same":
                cls, why = "ambiguous", f"根因/机制证据不支持合并（root={root}, mechanism={mech}）"
            elif fix == "different":
                cls, why = "variant", "根因与机制相同但修复不同——是修复补充/变体，不是同一条"
            else:
                why = None
        elif cls == "variant" and (root != "same" or mech != "same"):
            cls, why = "ambiguous", "旧变体判断没有确认同一具体根因和机制，请按新规则核对"
        else:
            why = None
        if cls != before:
            c["_guard"] = why
            reasons.append(f"证据一致性校验：{c.get('candidate_case')} 由 {before} 降为 {cls}（{why}）")
        c["_classification"] = cls
    return reasons


# ---------------------------------------------------------------- 读取与规范化

def _norm_classification(value):
    v = str(value or "").strip().lower()
    alias = {
        "duplicate": "duplicate", "exact_duplicate": "duplicate", "exact": "duplicate",
        "covered": "covered", "covered_by": "covered", "existing_coverage": "covered",
        "variant": "variant", "variant_of": "variant",
        "new": "new_pattern", "new_pattern": "new_pattern", "novel": "new_pattern",
        "ambiguous": "ambiguous", "uncertain": "ambiguous",
        "insufficient_evidence": "ambiguous", "insufficient": "ambiguous",
    }
    return alias.get(v, v)


def _norm_confidence(value):
    v = str(value or "").strip().lower()
    return {"high": "high", "medium": "medium", "mid": "medium", "low": "low"}.get(v, v)


def _result_paths(results_dir: Path):
    if not results_dir.is_dir():
        return [], []
    primary = sorted(p for p in results_dir.glob("*.result.json"))
    reviews = sorted(p for p in results_dir.glob("*.review*.json"))
    return primary, reviews


def load_agent_json(path: Path):
    """读子 agent 结果；容忍单个 JSON 围栏与前后解释，但只接受一个 JSON 值。

    结构优先：完整 JSON、或恰好一个 ```json 围栏。围栏外只把显式的
    `Correction:` / `Actual:` 内容、或独立成行的第二个 JSON 值当作第二份结果；
    普通解释文字里的数字、引号或 "true" 不参与解析。
    """
    text = path.read_text(encoding="utf-8-sig").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 先按围栏边界判断结构：未闭合或第二个围栏也拒绝，不能让正则只看到“完整的第一个”。
    fence_count = text.count("```")
    if fence_count % 2:
        raise ValueError("JSON 围栏未闭合；请只返回一个完整围栏")
    if fence_count > 2:
        raise ValueError("发现多个 JSON 围栏，无法确定哪一个是结果")

    fence_re = re.compile(r"```(?:json)?\s*(.*?)```", flags=re.I | re.S)
    fences = list(fence_re.finditer(text))
    if fences:
        fence = fences[0]
        try:
            value = json.loads(fence.group(1).strip())
        except json.JSONDecodeError as exc:
            raise ValueError("围栏里没有合法 JSON 值；需要单个 JSON 对象") from exc
        outside = text[:fence.start()] + text[fence.end():]
        _reject_second_result(outside)
        return value

    # 没有围栏：只接受第一段合法对象/数组；后面若还有显式更正或独立 JSON 值，拒绝。
    decoder = json.JSONDecoder()
    selected, end = None, None
    for i, ch in enumerate(text):
        if ch not in "{[":
            continue
        try:
            selected, length = decoder.raw_decode(text[i:])
        except json.JSONDecodeError:
            continue
        end = i + length
        break
    if selected is None:
        raise ValueError("没有找到 JSON 值；需要单个 JSON 对象")
    _reject_second_result(text[end:])
    return selected


def _reject_second_result(text: str):
    """在已选结果之后检查第二份结果；普通解释文字不报错。"""
    marker = re.search(r"(?im)^[ \t]*(?:correction|actual|修正|实际结果)[ \t]*:[ \t]*", text)
    if marker:
        rest = text[marker.end():].strip()
        try:
            json.loads(rest)
        except json.JSONDecodeError as exc:
            raise ValueError("更正内容不是合法 JSON；请只返回一个完整结果") from exc
        raise ValueError("找到多个 JSON 值，无法确定哪一个是结果；请只返回一个 JSON 对象")

    decoder = json.JSONDecoder()
    for match in re.finditer(r"(?m)^[ \t]*", text):
        offset = match.end()
        line = text[offset:].split("\n", 1)[0].strip()
        if not line or line.startswith("```"):
            continue
        if line in ("null", "true", "false"):
            raise ValueError("找到多个 JSON 值，无法确定哪一个是结果；请只返回一个 JSON 对象")
        if re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?", line):
            raise ValueError("找到多个 JSON 值，无法确定哪一个是结果；请只返回一个 JSON 对象")
        if line[:1] == '"':
            try:
                json.loads(line)
            except json.JSONDecodeError:
                continue
            raise ValueError("找到多个 JSON 值，无法确定哪一个是结果；请只返回一个 JSON 对象")
        if line[:1] in "{[":
            try:
                # 从该行在原文中的位置解析，允许对象跨行；尾部解释不影响“这是第二份结果”。
                decoder.raw_decode(text[offset:])
            except json.JSONDecodeError:
                continue
            raise ValueError("找到多个 JSON 值，无法确定哪一个是结果；请只返回一个 JSON 对象")


def load_results(results_dir: Path):
    """返回 (primary_by_key, reviews_by_key, load_errors)。"""
    primary, reviews = _result_paths(results_dir)
    prim, revs, errors = {}, {}, []
    duplicate_keys = set()
    for path in primary:
        try:
            doc = load_agent_json(path)
        except Exception as exc:
            errors.append(f"{path.name}: JSON 解析失败（{exc}）")
            continue
        if not isinstance(doc, dict):
            errors.append(f"{path.name}: 顶层必须是 JSON 对象（实际 {type(doc).__name__}）")
            continue
        key = str(doc.get("draft_key") or doc.get("draft") or "").strip()
        if not key:
            errors.append(f"{path.name}: 缺 draft_key")
            continue
        doc["_file"] = path.name
        doc["_sha256"] = _file_sha(path)
        if key in prim or key in duplicate_keys:
            duplicate_keys.add(key)
            prim.pop(key, None)
            errors.append(
                f"{path.name}: 同一草稿 {key} 有第二份 primary 结果；"
                "只允许一个规范结果文件，删掉重复/旧结果后重跑"
            )
            continue
        prim[key] = doc
    for path in reviews:
        try:
            doc = load_agent_json(path)
        except Exception as exc:
            errors.append(f"{path.name}: JSON 解析失败（{exc}）")
            continue
        if not isinstance(doc, dict):
            errors.append(f"{path.name}: 顶层必须是 JSON 对象（实际 {type(doc).__name__}）")
            continue
        key = str(doc.get("draft_key") or doc.get("draft") or "").strip()
        if not key:
            errors.append(f"{path.name}: 缺 draft_key")
            continue
        doc["_file"] = path.name
        doc["_sha256"] = _file_sha(path)
        revs.setdefault(key, []).append(doc)
    return prim, revs, errors


# ---------------------------------------------------------------- 校验

def validate_primary(order, doc):
    errors = []
    if "final_decision" in doc:
        if (order.get("draft", {}).get("layout") == "markdown"
                and isinstance(doc["final_decision"], dict)
                and doc["final_decision"].get("action") in ("new_pattern", "variant")):
            return ["仅有复盘，先补案例草稿再评估新增或更新"]
        return decision_errors(doc["final_decision"],
                               {str(c["id"]) for c in order.get("candidates") or []})
    if (order.get("schema") != "groom-work-order/v1"
            or "actions" in (order.get("instructions") or {})
            or order.get("draft", {}).get("layout") == "markdown"):
        return ["本工作单需要 final_decision，不能只提交候选比较结果"]
    if not isinstance(doc.get("comparisons"), list) or not doc["comparisons"]:
        errors.append("comparisons 必须是非空列表")
        return errors
    allowed = {str(c.get("id")) for c in order.get("candidates") or []}
    seen = {}
    for i, cmp in enumerate(doc["comparisons"], 1):
        if not isinstance(cmp, dict):
            errors.append(f"comparisons[{i}] 不是对象")
            continue
        cid = str(cmp.get("candidate_case") or cmp.get("candidate") or "").strip()
        if cid not in allowed:
            errors.append(f"comparisons[{i}] 的候选 `{cid}` 不在工作单里（允许：{sorted(allowed)}）")
            continue
        if cid in seen:
            errors.append(f"候选 `{cid}` 出现了两次")
            continue
        seen[cid] = cmp
        classification = _norm_classification(cmp.get("classification"))
        if classification not in VALID_CLASSIFICATIONS:
            errors.append(f"候选 `{cid}` 的 classification 非法：`{cmp.get('classification')}`")
        cmp["_classification"] = classification
        confidence = _norm_confidence(cmp.get("confidence"))
        if confidence not in VALID_CONFIDENCE:
            errors.append(f"候选 `{cid}` 的 confidence 非法：`{cmp.get('confidence')}`")
        cmp["_confidence"] = confidence
        if not str(cmp.get("rationale") or "").strip():
            errors.append(f"候选 `{cid}` 缺 rationale")
        evidence = cmp.get("evidence")
        if evidence is not None and not isinstance(evidence, dict):
            errors.append(f"候选 `{cid}` 的 evidence 不是对象")
        elif isinstance(evidence, dict):
            for axis, verdict in evidence.items():
                if axis not in VALID_AXES:
                    errors.append(f"候选 `{cid}` 的 evidence 轴非法：`{axis}`")
                elif str(verdict) not in VALID_AXIS_VERDICTS:
                    errors.append(f"候选 `{cid}` 的 evidence.{axis} 取值非法：`{verdict}`")
    missing = sorted(allowed - set(seen))
    if missing:
        errors.append(f"未覆盖工作单里的候选：{missing}（必须逐条给结论，不能只评价看起来像的）")
    doc["_by_candidate"] = seen
    return errors


# ---------------------------------------------------------------- 聚合

def aggregate(order, doc, review_docs, meta):
    if "final_decision" in doc:
        return assessment_for(doc["final_decision"], meta.get("authoritative"))
    # 旧结果只用于继续处理已落盘工作单，新提示词始终产出 final_decision。
    reasons = []
    comparisons = doc.get("_by_candidate") or {}
    reasons.extend(apply_evidence_guard(comparisons.values()))

    strong = [c for c in comparisons.values()
              if c.get("_classification") in MERGE_CLASSES and c.get("_confidence") == "high"]
    medium_merge = [c for c in comparisons.values()
                    if c.get("_classification") in MERGE_CLASSES and c.get("_confidence") == "medium"]
    variants = [c for c in comparisons.values() if c.get("_classification") == "variant"]
    news = [c for c in comparisons.values() if c.get("_classification") == "new_pattern"]
    ambiguous = [c for c in comparisons.values() if c.get("_classification") == "ambiguous"]

    if ambiguous:
        reasons.append(f"{len(ambiguous)} 条候选被 agent 判为 ambiguous")
    low = [c for c in comparisons.values() if c.get("_confidence") == "low"]
    if low:
        reasons.append(f"{len(low)} 条候选置信度为 low")

    proposed, candidate, confidence = "ambiguous", None, "low"

    if strong:
        ids = sorted({str(c.get("candidate_case") or c.get("candidate")) for c in strong})
        if len(ids) > 1:
            reasons.append(f"多个候选被高置信度判为重复/覆盖：{ids}——不自动选一个")
        else:
            candidate = ids[0]
            # duplicate 优先于 covered（更具体）
            cls = "duplicate" if any(c.get("_classification") == "duplicate" for c in strong) else "covered"
            proposed, confidence = cls, "high"
    elif medium_merge:
        reasons.append("只有中置信度的重复/覆盖建议——按保守规则降为 ambiguous")
    elif variants:
        ids = sorted({str(c.get("candidate_case") or c.get("candidate")) for c in variants})
        if len(ids) == 1:
            confidence = "high" if all(c.get("_confidence") == "high" for c in variants) else "medium"
            proposed, candidate = "variant", ids[0]
        else:
            reasons.append(f"variant 指向多个候选：{ids}——不自动选一个")
    elif news and len(news) == len(comparisons):
        confidences = {c.get("_confidence") for c in news}
        if confidences <= {"high"}:
            proposed, confidence = "new_pattern", "high"
        elif confidences <= {"high", "medium"}:
            proposed, confidence = "new_pattern", "medium"
        else:
            reasons.append("new_pattern 结论含 low 置信度")
    else:
        reasons.append("候选结论不一致或不足以支持一个分类")

    # 复核 agent：只能往保守方向拉，不能把 ambiguous 变成 covered
    for review in review_docs:
        verdict = str(review.get("verdict") or "").strip().lower()
        if verdict in ("challenge", "challenged", "reject") or review.get("false_merge_risk") is True:
            proposed, candidate, confidence = "ambiguous", None, "low"
            reasons.append("复核 agent challenge / 标记 false_merge_risk")
        elif verdict in ("insufficient", "insufficient_evidence"):
            proposed, candidate, confidence = "ambiguous", None, "low"
            reasons.append("复核 agent 认为证据不足")
        issues = review.get("issues") or []
        if issues:
            reasons.extend(f"复核：{i}" for i in issues[:5])

    authoritative = bool(meta.get("authoritative"))
    if not authoritative:
        reasons.append("快照非权威（离线或索引不可用）——不能据此升格")

    # 复核 agent 的 confirm 只是证据，不再凭空制造一次人工授权。challenge /
    # insufficient 已在上面把结论降为 ambiguous；confirm 附带的 issues 仍是待复核项。
    review_issues = any(bool(review.get("issues")) for review in review_docs)
    review_required = (
        proposed not in MERGE_CLASSES + ("variant", "new_pattern")
        or confidence != "high"
        or bool(ambiguous or low)
        or review_issues
        or not authoritative
    )
    insufficient = any(
        str(review.get("verdict") or "").strip().lower()
        in ("insufficient", "insufficient_evidence")
        for review in review_docs
    )
    disposition = ("deferred" if insufficient or not authoritative
                   else ("question" if review_required else "ready"))

    rationale = str(doc.get("rationale") or "").strip()
    if not rationale:
        picked = comparisons.get(candidate) if candidate else None
        rationale = str((picked or {}).get("rationale") or "").strip()
    if not rationale and reasons:
        rationale = "；".join(reasons[:3])
    if not rationale:
        rationale = "agent 未给出可读理由"

    return {
        "proposed_novelty": proposed,
        "candidate_case": candidate,
        "confidence": confidence,
        "review_required": review_required,
        "disposition": disposition,
        "rationale": rationale[:MAX_RATIONALE],
        "review_reasons": reasons,
        "alternatives": [
            {
                "candidate_case": str(c.get("candidate_case") or c.get("candidate")),
                "classification": c.get("_classification"),
                "confidence": c.get("_confidence"),
                "rationale": str(c.get("rationale") or "")[:800],
            }
            for c in comparisons.values()
            if str(c.get("candidate_case") or c.get("candidate")) != candidate
        ],
    }


# ---------------------------------------------------------------- 状态文档

def _file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _first_case(path: Path):
    data = load_yaml(path)
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list) or not data["cases"]:
        return None
    first = data["cases"][0]
    return first if isinstance(first, dict) else None


def _draft_case(path: Path):
    data = load_yaml(path)
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, list) or len(cases) != 1 or not isinstance(cases[0], dict):
        count = len(cases) if isinstance(cases, list) else 0
        raise ValueError(f"groom 草稿 cases 必须恰好 1 条（实际 {count} 条）；多条请拆分，空条请补齐")
    return cases[0]


def validate_binding(order, meta, result, snapshot_root: Path):
    """校验快照 ↔ 工作单 ↔ 结果 ↔ 草稿内容 ↔ 候选内容是否同一次评估。

    不信任"从预期路径加载"这件事：commit、工作单 id、草稿指纹、候选 id 与候选内容
    都在这里重新计算并对照。
    """
    errors = []
    draft = order.get("draft") or {}
    key = str(draft.get("draft_key") or "")
    order_snapshot = order.get("snapshot") or {}
    if order_snapshot.get("commit") != meta.get("commit"):
        errors.append(
            f"工作单快照 {str(order_snapshot.get('commit'))[:12]} 与 --snapshot 的 "
            f"{str(meta.get('commit'))[:12]} 不一致"
        )
    draft_path = Path(str(draft.get("case_file") or ""))
    if not draft_path.is_absolute():
        draft_path = Path(meta.get("repo") or Path.cwd()) / draft_path
    if draft_path.exists():
        try:
            layout = draft.get("layout")
            if order.get("schema") == SCHEMA_WORK_ORDER:
                current = (Draft(key, draft_path, layout) if layout == "markdown"
                           else Draft.from_case_file(draft_path))
                if not draft.get("source_sha256") or source_changed(current, draft):
                    errors.append("原始草稿或配套复盘在生成工作单后发生变化")
            draft_case = (read_postmortem(draft_path) if draft.get("layout") == "markdown"
                          else _draft_case(draft_path))
        except Exception as exc:
            errors.append(f"草稿读不出来：{exc}")
            draft_case = {}
    else:
        errors.append(f"草稿文件不存在：{draft_path}")
        draft_case = {}
    current_draft_sha = case_fingerprint(draft_case) if draft_case else None
    if current_draft_sha and current_draft_sha != draft.get("case_sha256"):
        errors.append(
            "草稿在生成工作单之后被改过（工作单 "
            f"{str(draft.get('case_sha256'))[:12]} ≠ 现状 {current_draft_sha[:12]}）"
        )

    candidate_bindings = []
    for cand in order.get("candidates") or []:
        rel = str(cand.get("file") or "")
        cpath = snapshot_root / rel
        ccase = _first_case(cpath) if cpath.exists() else None
        if ccase is None:
            errors.append(f"候选 {cand.get('id')} 的内容在快照里读不到：{rel}")
            continue
        csha = canonical_content_sha(ccase)
        if cand.get("content_sha256") and cand["content_sha256"] != csha:
            errors.append(f"候选 {cand.get('id')} 内容与工作单不一致")
        candidate_bindings.append({"id": str(cand.get("id")), "content_sha256": csha})

    work_id = work_order_id(order)
    if result is not None:
        for field, expected in (
            ("work_order_id", work_id),
            ("snapshot_commit", meta.get("commit")),
            ("draft_sha256", draft.get("case_sha256")),
        ):
            if str(result.get(field) or "") != str(expected or ""):
                errors.append(
                    f"结果字段 {field} 与工作单不一致（结果 {str(result.get(field))[:16]}，"
                    f"期望 {str(expected)[:16]}）"
                )
        ids = result.get("candidate_ids")
        if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
            errors.append("candidate_ids 必须是工作单候选编号列表")
            ids = []
        got_ids = sorted(ids)
        want_ids = sorted(str(c.get("id")) for c in order.get("candidates") or [])
        if got_ids != want_ids:
            errors.append(f"结果候选集与工作单不一致（结果 {got_ids}，工作单 {want_ids}）")

    return {
        "ok": not errors,
        "errors": errors,
        "draft_case": draft_case,
        "draft_sha256": draft.get("case_sha256"),
        "content_sha256": canonical_content_sha(draft_case) if draft_case else None,
        "candidate_bindings": candidate_bindings,
        "work_order_id": work_id,
    }


def _history(existing):
    hist = existing.get("history") if isinstance(existing, dict) else None
    return list(hist) if isinstance(hist, list) else []


def build_assessment(order, doc, review_docs, meta, existing, errors, binding):
    draft = order.get("draft") or {}
    key = str(draft.get("draft_key") or "")
    human = dict(existing.get("human_decision")) if isinstance(existing.get("human_decision"), dict) else None
    binding_ok = bool(binding.get("ok"))

    if binding_ok and not errors:
        assessment = aggregate(order, doc, review_docs, meta)
    else:
        assessment = {
            "proposed_novelty": ("ambiguous" if order.get("schema") == "groom-work-order/v1"
                                 and "final_decision" not in doc else None),
            "candidate_case": None,
            "confidence": "low",
            "review_required": False,
            "disposition": "deferred",
            "rationale": ("证据绑定失败：" if not binding_ok else "子 agent 结果未通过校验：")
                         + "；".join((binding.get("errors") or errors)[:5]),
            "review_reasons": (binding.get("errors") or errors)[:10],
            "alternatives": [],
        }

    result_hashes = [doc.get("_sha256")] if doc and doc.get("_sha256") else []
    reviewer_hashes = [r.get("_sha256") for r in review_docs if r.get("_sha256")]
    assessment_id = None
    if binding_ok:
        assessment_id = compute_assessment_id(
            commit=meta.get("commit"), draft_key=key,
            draft_sha=binding.get("draft_sha256") or "",
            content_sha=binding.get("content_sha256") or "",
            candidate_bindings=binding.get("candidate_bindings") or [],
            result_hashes=result_hashes, reviewer_hashes=reviewer_hashes,
        )

    human_ok = bool(
        human and assessment_id
        and human.get("assessment_id") == assessment_id
        and human.get("content_sha256") == (binding.get("content_sha256") or "")
    )
    gate_reason = None
    if not binding_ok:
        gate_reason = "binding-mismatch"
    elif not meta.get("authoritative"):
        gate_reason = "stale-snapshot"
    elif errors:
        gate_reason = "validation-failed"
    elif assessment.get("disposition") == "skipped":
        gate_reason = "no-increment"
    elif assessment.get("disposition") == "local_only":
        gate_reason = "local-only"
    elif assessment.get("disposition") == "deferred":
        gate_reason = "evidence-insufficient"
    elif assessment["review_required"]:
        gate_reason = "pending-human-review"

    now = now_iso()
    history = _history(existing)
    history.append({
        "at": now,
        "event": "assessed",
        "proposed_novelty": assessment["proposed_novelty"],
        "candidate_case": assessment.get("candidate_case"),
        "confidence": assessment.get("confidence"),
        "review_required": assessment.get("review_required"),
        "knowledge_commit": meta.get("commit"),
        "assessment_id": assessment_id,
        "content_sha256": binding.get("content_sha256"),
        "agent": (doc.get("agent") or {}).get("id") if isinstance(doc.get("agent"), dict) else None,
    })

    new_doc = {
        "schema": SCHEMA_ASSESSMENT,
        "draft": key,
        "draft_case_id": draft.get("case_id"),
        "draft_category": draft.get("category"),
        "draft_file": draft.get("case_file"),
        "source_sha256": draft.get("source_sha256"),
        "draft_sha256": draft.get("case_sha256"),
        "assessment_id": assessment_id,
        "content_binding": {
            "sha256": binding.get("content_sha256"),
            "fields": list(CANONICAL_CONTENT_FIELDS),
            "candidate_bindings": binding.get("candidate_bindings") or [],
        },
        "assessed_at": now,
        "assessment": assessment,
        "human_decision": human,
        "human_decision_history": list(existing.get("human_decision_history") or []),
        "human_decision_valid": human_ok,
        "review_state": ("binding-failed" if not binding_ok
                         else (assessment["disposition"] if assessment.get("disposition") in ("skipped", "deferred", "local_only")
                               else ("pending-review" if assessment["review_required"] else "ready"))),
        "promotion_gate": {"allowed": gate_reason is None, "blocked_reason": gate_reason},
        "provenance": {
            "compared_against_commit": meta.get("commit"),
            "compared_against_short": meta.get("short"),
            "target_ref": meta.get("ref"),
            "snapshot_fresh": meta.get("fresh"),
            "snapshot_authoritative": meta.get("authoritative"),
            "index_state": (meta.get("index") or {}).get("state"),
            "knowledge_worktree": meta.get("worktree"),
            "work_order_id": binding.get("work_order_id"),
            # 自动批次显式指定来源。普通工作单的运行编号随时间变，不纳入幂等比较。
            **({"run_id": order["run_id"]} if order.get("run_id") == "sediment-auto/v1" else {}),
            "binding_ok": binding_ok,
            "binding_errors": list(binding.get("errors") or []),
            "candidates": [str(c.get("id")) for c in order.get("candidates") or []],
            "candidate_titles": {
                str(c["id"]): c["title"] for c in order.get("candidates") or [] if c.get("title")
            },
            "candidate_files": {
                str(c.get("id")): c.get("file") for c in order.get("candidates") or []
            },
            "candidate_bindings": binding.get("candidate_bindings") or [],
            "result_sha256": result_hashes,
            "reviewer_sha256": reviewer_hashes,
            "pool_size": order.get("pool_size"),
            "omitted_candidates": order.get("omitted_candidates"),
            "agents": [
                {"role": "comparator", **(doc.get("agent") or {})},
            ] + [
                {"role": "reviewer", **(r.get("agent") or {})} for r in review_docs
            ],
            "result_files": [doc.get("_file")] + [r.get("_file") for r in review_docs],
            "recorded_at": now,
            "tool": "groom-record/v2",
        },
        "history": history[-50:],
    }
    old_history = existing.get("submission_history")
    new_doc["submission_history"] = list(old_history) if isinstance(old_history, list) else []
    old_binding = (existing.get("content_binding") or {}).get("sha256")
    same_assessment = bool(
        existing
        and existing.get("assessment_id") == assessment_id
        and old_binding == new_doc["content_binding"]["sha256"]
    )
    # 复跑相同的原始结果时保留已答复的版本，避免重复提问或撤销等待材料的选择。
    previous = (existing.get("assessment") or {}).get("answer_previous") or {}
    if (assessment_id and previous.get("assessment_id") == assessment_id
            and not errors and meta.get("authoritative")
            and old_binding == new_doc["content_binding"]["sha256"]
            and (existing.get("provenance") or {}).get("target_ref") == meta.get("ref")):
        return existing
    old_submission = existing.get("submission")
    if isinstance(old_submission, dict) and old_submission:
        # 同一次评估、同一份内容可以沿用提交证据；否则只把旧证据归档，
        # 绝不能让旧 PR 的迟到结果落到新评估上。
        new_doc["submission"] = dict(old_submission)
        if not same_assessment:
            rotate_submission(new_doc)
    return new_doc


def stable_view(doc):
    """幂等比较：时间戳与 history 不参与。"""
    clone = json.loads(json.dumps(doc, ensure_ascii=False))
    clone.pop("assessed_at", None)
    clone.pop("history", None)
    if isinstance(clone.get("provenance"), dict):
        clone["provenance"].pop("recorded_at", None)
    return clone


# ---------------------------------------------------------------- 报告 / marker

def print_report(doc, path):
    a = doc.get("assessment") or {}
    human = doc.get("human_decision") or {}
    gate = doc.get("promotion_gate") or {}
    print(f"\nDraft: {doc.get('draft')}（建议 id: {doc.get('draft_case_id') or '未填'}）")
    print(f"  知识快照: {doc.get('provenance', {}).get('compared_against_short')}"
          f" · {'fresh' if doc.get('provenance', {}).get('snapshot_fresh') else 'STALE'}")
    action = a.get("proposed_novelty")
    label = LABELS.get(action, action or "暂留草稿")
    print(f"  建议 {label}" + (f"（{a['candidate_case']}）" if a.get("candidate_case") else ""))
    print(f"  {a.get('rationale')}")
    for item in a.get("review_reasons") or []:
        print(f"  {item}")
    if human:
        print(f"  旧决定 {human.get('decision')}（{human.get('by') or '未署名'}）")
    if gate.get("blocked_reason") == "local-only" or (
            action in LOCAL_POSTMORTEMS and not gate.get("blocked_reason")):
        print("  复盘留在本地 inbox，不推送、不提 PR。")
    elif gate.get("blocked_reason"):
        print(f"  不提交（{gate['blocked_reason']}）")
    else:
        print("  可准备提交，仍需复核和 PR 审核")
    print(f"  状态文件 {path}")
    if a.get("proposed_novelty") in MERGE_CLASSES:
        print("  可做: 复核候选 case / 附证据 / 保留为独立 variant / 延后")
    elif a.get("proposed_novelty") == "variant" and not gate.get("blocked_reason"):
        print("  可做: 整篇替换候选（先合并进草稿再评估）/ 保留独立 / 延后")


def pr_marker(doc, submitted_case_id=None, target_ref=None):
    """PR body 里的 provenance marker。

    `target_ref` 是这次评估对着的目标 ref（快照 meta 的 `ref`）；没给就用 sidecar 里
    已记录的 provenance.target_ref。meta 没有这个字段时不输出该行。
    """
    a = doc.get("assessment") or {}
    human = doc.get("human_decision") or {}
    binding = doc.get("content_binding") or {}
    target_ref = target_ref or (doc.get("provenance") or {}).get("target_ref")
    human_valid = bool(
        doc.get("human_decision_valid")
        and human.get("assessment_id")
        and human.get("assessment_id") == doc.get("assessment_id")
        and human.get("content_sha256") == binding.get("sha256")
    )
    decision = human.get("decision") if human_valid else "pending"
    candidate = human.get("candidate_case") if human_valid else a.get("candidate_case")
    ref_line = f"target_ref: {target_ref}\n" if target_ref else ""
    return (
        "<!-- groom-assessment\n"
        "schema: groom-pr/v2\n"
        f"draft: {doc.get('draft')}\n"
        f"case_id: {doc.get('draft_case_id') or ''}\n"
        f"submitted_case_id: {submitted_case_id or doc.get('draft_case_id') or ''}\n"
        f"category: {doc.get('draft_category') or ''}\n"
        f"assessed_commit: {doc.get('provenance', {}).get('compared_against_commit')}\n"
        f"{ref_line}"
        f"assessment_id: {doc.get('assessment_id') or ''}\n"
        f"assessed_content_sha256: {binding.get('sha256') or ''}\n"
        f"proposed_novelty: {a.get('proposed_novelty')}\n"
        f"candidate_case: {candidate or ''}\n"
        f"human_decision: {decision}\n"
        f"human_decision_assessment_id: {human.get('assessment_id') if human_valid else ''}\n"
        f"human_decision_content_sha256: {human.get('content_sha256') if human_valid else ''}\n"
        f"review_required: {'true' if a.get('review_required') else 'false'}\n"
        f"approval_stale: {'true' if human and not human_valid else 'false'}\n"
        "-->\n"
    )


def main():
    ap = argparse.ArgumentParser(description="记录 Agent Groom 评估（校验 + 保守聚合 + 本地状态）")
    ap.add_argument("--snapshot", default=None, help="groom_snapshot.py --json 的 meta")
    ap.add_argument("--work-orders", default=None, help="groom_candidates.py 生成的工作单")
    ap.add_argument("--results-dir", default=None, help="子 agent 结果目录（*.result.json / *.review*.json）")
    ap.add_argument("--draft-key", default=None, help="--pr-marker 时指定草稿 key")
    ap.add_argument("--submitted-case-id", default=None,
                    help="--pr-marker 时最终提交的 case id（升格时改了 id 就填这里）")
    ap.add_argument("--pr-marker", action="store_true", help="输出可贴进 PR body 的 provenance marker")
    ap.add_argument("--json", action="store_true", help="输出机器可读摘要")
    ap.add_argument("--report", action="store_true", help="打印逐草稿的人读报告")
    args = ap.parse_args()

    if args.pr_marker:
        if not args.draft_key:
            ap.error("--pr-marker 需要 --draft-key")
        # 找 inbox：有 --snapshot 用它，否则用当前仓库
        if args.snapshot:
            meta = load_json(Path(args.snapshot))
            inbox = shared_inbox(Path(meta["repo"]))
        else:
            meta = {}
            inbox = shared_inbox(Path.cwd())
        doc = load_assessment(inbox, args.draft_key)
        if not doc:
            print(f"没有找到 {args.draft_key} 的评估状态", file=sys.stderr)
            return 3
        print(pr_marker(doc, submitted_case_id=args.submitted_case_id,
                        target_ref=meta.get("ref")), end="")
        return 0

    if not (args.snapshot and args.work_orders and args.results_dir):
        ap.error("需要 --snapshot / --work-orders / --results-dir（或用 --pr-marker）")

    meta = load_json(Path(args.snapshot))
    orders_doc = load_json(Path(args.work_orders))
    if not meta.get("ok"):
        print(f"快照不可用：{meta.get('fetch_error')}", file=sys.stderr)
        return 2
    orders = orders_doc.get("orders") or []
    if not orders:
        print("工作单里没有草稿（跳过）")
        return 0

    prim, revs, load_errors = load_results(Path(args.results_dir))
    inbox = shared_inbox(Path(meta["repo"]))
    by_key = {str(o["draft"]["draft_key"]): o for o in orders}
    snapshot_root = Path(meta.get("worktree") or "")

    summaries, written, unchanged = [], [], []
    any_binding_failure = False
    for key, order in by_key.items():
        doc = prim.get(key)
        # 只把与本草稿有关的读取错误带进来：结果目录里别的草稿坏了，不应污染这一份。
        input_errors = [e for e in load_errors if key.lower() in str(e).lower()]
        errors = list(input_errors)
        if doc is None:
            errors = errors or ["没有收到该草稿的比对结果"]
        else:
            errors += validate_primary(order, doc)
        review_docs = revs.get(key, [])
        if doc and isinstance(doc.get("final_decision"), dict) and any(
                str(r.get("verdict")).strip().lower() != "confirm"
                or r.get("issues") or r.get("false_merge_risk") for r in review_docs):
            response = doc["final_decision"].get("review_response")
            if not isinstance(response, str) or not response.strip():
                errors.append("请先在 review_response 说明如何处理复核疑点")
        binding = validate_binding(order, meta, doc, snapshot_root)
        expected_work = work_order_id(order)
        for review in review_docs:
            for field, expected in (
                ("work_order_id", expected_work),
                ("snapshot_commit", meta.get("commit")),
                ("draft_sha256", order.get("draft", {}).get("case_sha256")),
            ):
                if str(review.get(field) or "") != str(expected or ""):
                    binding["errors"].append(
                        f"复核结果 {review.get('_file')} 的 {field} 与工作单不一致"
                    )
                    binding["ok"] = False
        if input_errors:
            binding["ok"] = False
            binding["errors"].extend(input_errors)
        if not binding["ok"]:
            any_binding_failure = True
            errors = list(binding["errors"]) + errors

        path = assessment_path(inbox, key)
        def _replace(existing):
            new_doc = build_assessment(order, doc or {}, review_docs, meta, existing, errors, binding)
            if existing and stable_view(existing) == stable_view(new_doc):
                return None
            return new_doc

        try:
            new_doc, changed = update_assessment(inbox, key, _replace)
        except yaml.YAMLError as exc:
            # 锁不可用、权限错误等不是“坏 YAML”，不能借恢复名义覆盖现态。
            backup = path.with_suffix(path.suffix + f".corrupt-{now_iso().replace(':', '')}")
            path.replace(backup)
            errors.append(f"旧状态解析失败，已备份到 {backup.name}（{exc}）")
            new_doc, changed = update_assessment(inbox, key, _replace)

        if changed:
            written.append(key)
            state = "written"
        else:
            unchanged.append(key)
            state = "unchanged"
        summaries.append({"draft": key, "state": state,
                          "path": str(assessment_path(inbox, key)),
                          "assessment": new_doc["assessment"],
                          "human_decision": new_doc.get("human_decision"),
                          "gate": new_doc["promotion_gate"]})
        if args.report:
            print_report(new_doc, assessment_path(inbox, key))

    if args.json:
        print(dump_json({"schema": "groom-record-summary/v1", "run_id": orders_doc.get("run_id"),
                         "written": written, "unchanged": unchanged, "drafts": summaries}))
    else:
        print(f"记录完成：写入 {len(written)} 份、未变 {len(unchanged)} 份"
              f"（快照 {meta.get('short')}）")
        for s in summaries:
            a = s["assessment"]
            print(f"  - {s['draft']}: {a.get('proposed_novelty')}"
                  + (f" → {a.get('candidate_case')}" if a.get("candidate_case") else "")
                  + ("（需复核）" if a.get("review_required") else "")
                  + ("" if s["state"] == "written" else "（未变）"))
        if load_errors:
            print("  ⚠ 结果目录有读取问题：" + "；".join(load_errors[:3]))
    return 2 if any_binding_failure else 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
