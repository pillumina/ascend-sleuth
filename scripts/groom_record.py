#!/usr/bin/env python3
# groom_record.py —— 校验子 agent 结果、保守聚合、写本地评估状态
#
# 职责边界（这是整套 Agent Groom 的安全阀）：
#   - **校验**：子 agent 的 JSON 必须是工作单里列出的候选、枚举合法、每条候选都有结论；
#     结果无效时不生成可批准的评估编号。
#   - **聚合**：给出一项有依据的处置建议，另列可能改变分类、目标或范围的疑点。
#   - **人机分家**：`human_decision` 只由 groom_decide.py 写；本脚本重跑时原样保留，
#     绝不覆盖，也不把 agent 建议写成决定。
#   - **provenance**：记录 compared_against_commit、候选清单、agent id、索引状态、是否权威。
#
# 子 agent 不写任何 Case 文件、不升格、不合并——它们只返回 JSON，本脚本只写本地 sidecar。
#
# 用法：
#   python3 scripts/groom_record.py --snapshot snapshot.json --work-orders work.json --results-dir results/
#   python3 scripts/groom_record.py ... --json
# 旧 PR 的兼容选项见 --help。新 PR 通过 groom_recheck.py --draft-key 在本地复核。
#
# 退出码：0 = 记录完成（可以含 review_required）；2 = 工作单、快照或比对结果不可用；3 = 缺少评估。

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from groom_candidates import (
    DETAIL_FORMATS, DETAIL_REFS, DRAFT_METADATA, INLINE_INPUT, LINE_REFS, MAX_INPUT_CHARS,
    agent_directory, candidate_inputs,
    detail_ref, result_header, verify_agent_input,
)
from groom_causality import (
    CAUSAL_LEVELS, EFFECTS, PROMOTING, REVIEW_SCHEMA, expand_review_refs, promotion_issue, review_issues,
    case_sources, evidence_feedback, feedback_lines, link_reasons, resolve_evidence, source_hashes, source_limits,
    source_questions, source_texts,
)
from groom_common import (
    SCHEMA_WORK_ORDER, aggregation_review_reason, json_case, stable_sha,
    SCHEMA_ASSESSMENT, VALID_AXIS_VERDICTS, VALID_AXES, VALID_CLASSIFICATIONS,
    VALID_CONFIDENCE, CANONICAL_CONTENT_FIELDS, assessment_path, canonical_content_sha,
    case_fingerprint, compute_assessment_id, draft_source_sha, dump_json, find_drafts, load_assessment,
    load_json, load_yaml, now_iso, shared_inbox, work_order_id, write_assessment,
)
from _cli import main_entry

MAX_RATIONALE = 4000
MERGE_CLASSES = ("duplicate", "covered")


def apply_evidence_guard(comparisons):
    """用 agent 自己给出的证据轴，拦住与分类自相矛盾的结论。

    这不是第二个语义比较器：它只读 `evidence` 里已经写下的 same/different/unknown。
    规则（保守方向）：
      - 判 duplicate/covered，但 root_cause 或 mechanism 不是 same → 降为 ambiguous；
      - 根因/机制相同、但 fix 明确不同 → 降为 variant（是修复补充/变体，不是同一条）；
      - 根因与机制都不同，或根因、机制、触发条件都没有相同证据，不推荐并入变体。
    没有 evidence 轴（None/缺字段）不视为 same——合并结论必须有证据。
    """
    for c in comparisons:
        cls = c.get("_classification")
        ev = c.get("evidence") if isinstance(c.get("evidence"), dict) else {}
        root = str(ev.get("root_cause") or "unknown")
        mech = str(ev.get("mechanism") or "unknown")
        fix = str(ev.get("fix") or "unknown")
        before = cls
        if cls in MERGE_CLASSES:
            if root != "same" or mech != "same":
                labels = {"same": "相同", "different": "不同", "unknown": "未核实"}
                cls, why = "ambiguous", f"根因{labels[root]}，失效机制{labels[mech]}，不足以确认覆盖"
            elif fix == "different":
                cls, why = "variant", "根因与机制相同，但修复措施不同"
            else:
                why = None
        elif cls == "variant" and root == mech == "different":
            cls, why = "ambiguous", "根因和机制都不同"
        elif cls == "variant" and "same" not in (root, mech, ev.get("trigger")):
            cls, why = "ambiguous", "缺少相同根因、机制或触发条件的证据"
        elif cls == "new_pattern" and root == mech == fix == "same":
            cls, why = "ambiguous", "根因、机制和修复均相同，请解释新增案例的依据"
        elif cls == "new_pattern" and not (root == mech == "different") and not all(k in ev for k in VALID_AXES):
            cls, why = "ambiguous", "摘要未同时排除相同根因和机制，请补读候选详情"
        else:
            why = None
        if cls != before:
            c["_guard"] = f"{why}（原比对记录：{_text(c.get('rationale'))}）"
        c["_classification"] = cls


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
    reviews = sorted(p for p in results_dir.glob("*.review*.json") if p not in primary)
    return primary, reviews


def load_agent_json(path: Path):
    return parse_agent_json(path.read_bytes())


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 字段 {key} 重复，不能确定使用哪一条")
        result[key] = value
    return result


def parse_agent_json(raw, *, unique=False):
    """读子 agent 结果；容忍单个 JSON 围栏与前后解释，但只接受一个 JSON 值。

    结构优先：完整 JSON、或恰好一个 ```json 围栏。围栏外只把显式的
    `Correction:` / `Actual:` 内容、或独立成行的第二个 JSON 值当作第二份结果；
    普通解释文字里的数字、引号或 "true" 不参与解析。
    """
    text = raw.decode("utf-8-sig").strip()
    hook = _unique_fields if unique else None
    try:
        return json.loads(text, object_pairs_hook=hook)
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
            value = json.loads(fence.group(1).strip(), object_pairs_hook=hook)
        except json.JSONDecodeError as exc:
            raise ValueError("围栏里没有合法 JSON 值；需要单个 JSON 对象") from exc
        outside = text[:fence.start()] + text[fence.end():]
        _reject_second_result(outside)
        return value

    # 没有围栏：只接受第一段合法对象/数组；后面若还有显式更正或独立 JSON 值，拒绝。
    decoder = json.JSONDecoder(object_pairs_hook=hook)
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


def _followup_plan(order, raw):
    """首轮只能排除根因和机制明确不同的候选，剩余序号必须一次列全。"""
    first = parse_agent_json(raw, unique=True)
    if (not order or order.get("detail_format") != DETAIL_REFS or order.get("agent_input") != INLINE_INPUT
            or not isinstance(first, dict) or first.get("work_order_id") != order.get("work_order_id")
            or order["work_order_id"] != work_order_id(order)):
        raise ValueError("补读请求与本稿工作单不符")
    if (first.keys() - {"work_order_id", "need_details", "comparisons", "schema"}
            or first.get("schema", INLINE_INPUT) != INLINE_INPUT):
        raise ValueError("首轮补读请求混入其他字段，不能舍弃因果审核或疑点")
    requested = first.get("need_details")
    pending = set(range(1, len(order["candidates"]) + 1))
    if (not isinstance(requested, list) or not requested
            or any(type(n) is not int or n not in pending for n in requested)
            or len(set(requested)) != len(requested)):
        raise ValueError("need_details 须为本单不重复的候选序号")
    pending.difference_update(requested)
    done = first.get("comparisons", [])
    if not isinstance(done, list):
        raise ValueError("首轮 comparisons 须为列表")
    for item in done:
        n = item.get("candidate_no") if isinstance(item, dict) else None
        if (type(n) is not int or n not in pending or item.get("classification") != "new_pattern"
                or item.keys() - {"candidate_no", "classification", "confidence", "evidence", "rationale"}
                or item.get("evidence") != {"root_cause": "different", "mechanism": "different"}
                or item.get("confidence") not in VALID_CONFIDENCE or not _text(item.get("rationale"))):
            raise ValueError(f"首轮候选 {n} 重复或缺少可直接排除的依据")
        pending.remove(n)
    if pending:
        raise ValueError(f"首轮未覆盖候选 {sorted(pending)}，须给出排除依据或请求补读")
    _, files = candidate_inputs(order)
    budget = MAX_INPUT_CHARS
    sent, unavailable = {}, []
    for n in sorted(requested):
        body = files[f"{n}.json"]
        if len(body) <= budget:
            sent[n] = body
            budget -= len(body)
        else:
            unavailable.append(n)
    return done, sent, unavailable


def _request_path(results, order):
    # 不用模型提供的字符串拼路径。单号还绑定了候选顺序、提示词和详情格式。
    return agent_directory(results / "requests", work_order_id(order)) / "first.json"


def prepare_followup(work, results, key, raw):
    """核对已派发的原件，独占保存首轮，返回宿主应原样发送的第二条消息。"""
    orders = [o for o in load_json(work)["orders"] if o["draft"]["draft_key"] == key]
    if len(orders) != 1:
        raise ValueError("找不到唯一对应的草稿工作单")
    order = orders[0]
    _, sent, unavailable = _followup_plan(order, raw)
    folder = agent_directory(work.parent / "agents", order["work_order_id"])
    for n, body in sent.items():
        path = folder / f"{n}.json"
        if path.is_symlink() or path.read_bytes() != body.encode():
            raise ValueError(f"候选 {n} 详情已变化，请重建工作单")
    saved = _request_path(results, order)
    saved.parent.mkdir(parents=True, exist_ok=True)
    with saved.open("xb") as f:
        f.write(raw)
    refs = [{"candidate_no": n, "detail_ref": detail_ref(order, n)} for n in sent]
    numbers = sorted([*sent, *unavailable])
    reminder = f"首轮已保存。本轮清单 {numbers}，comparisons 仅返回这些序号各一次。"
    if refs:
        reminder += (f'已读项逐条带上 {json.dumps(refs, separators=(",", ":"))} 中对应的两个字段，'
                     '另填 classification、confidence、evidence、rationale。')
    if unavailable:
        reminder += f"超限 {unavailable} 标 ambiguous 并说明，省略 detail_ref。"
    reminder += f'顶层保留 "schema":"{INLINE_INPUT}"、"work_order_id":"{order["work_order_id"]}" 和完整 causal_review。'
    return "\n".join([*sent.values(), reminder])


def _join_followup(doc, order, raw):
    done, sent, unavailable = _followup_plan(order, raw)
    if (doc.get("schema") != INLINE_INPUT or not isinstance(doc.get("comparisons"), list)
            or not isinstance(doc.get("causal_review"), dict)):
        raise ValueError("补读后须按单稿格式返回本轮清单和 causal_review")
    for item in doc["comparisons"]:
        n = item.get("candidate_no") if isinstance(item, dict) else None
        if type(n) is not int or (n not in sent and n not in unavailable):
            raise ValueError(f"候选 {n} 不在本轮清单中，不能改写首轮判断")
        if n in sent and item.get("detail_ref") != detail_ref(order, n):
            raise ValueError(f"候选 {n} 缺少对应的 detail_ref 或与本单不符")
        if n in unavailable and ("detail_ref" in item or item.get("classification") != "ambiguous"):
            raise ValueError(f"候选 {n} 超限未补读，须标为 ambiguous")
    # 后续按完整单校验重复、漏项、证据和因果审核，不生成任何模型判断。
    return {**doc, "comparisons": [*done, *doc["comparisons"]]}


def expand_inline_result(doc, order):
    """只还原工作单已绑定的字段。原始响应仍按文件字节留指纹。"""
    if (not order or order.get("agent_input") != INLINE_INPUT
            or doc.get("work_order_id") != order.get("work_order_id")
            or order["work_order_id"] != work_order_id(order)):
        raise ValueError("简短结果与本稿工作单不符")
    header = result_header(order)
    del header["work_order_id"]  # 唯一应由模型回显的绑定字段，上面已核对。
    if (header.keys() | {"header", "draft", "need_details", "error"}) & doc.keys():
        raise ValueError("简短结果混入额外绑定字段或尚未完成")
    ids = header["candidate_ids"]
    missing = set(range(1, len(ids) + 1))
    comparisons = []
    if not isinstance(doc.get("comparisons"), list):
        raise ValueError("缺少候选比较")
    for item in doc["comparisons"]:
        n = item.get("candidate_no") if isinstance(item, dict) else None
        if type(n) is not int or n not in missing or "candidate_case" in item or "candidate" in item:
            raise ValueError("候选序号无效、重复或混入另一候选编号")
        missing.remove(n)
        comparisons.append({**item, "candidate_case": ids[n - 1]})
    if missing:
        raise ValueError("未覆盖所有候选序号")
    if "inline_prompt_sha256" in order and isinstance(doc.get("causal_review"), dict):
        doc = {**doc, "causal_review": expand_review_refs(doc["causal_review"], order["draft"])}
    return {**doc, **header, "comparisons": comparisons}


def load_results(results_dir: Path, orders=()):
    """按完整草稿键收集结果和错误，避免相似文件名互相影响。"""
    primary, reviews = _result_paths(results_dir)
    prim, revs, errors = {}, {}, {}
    by_file = {str(o["draft"]["draft_key"]) + ".result.json": o for o in orders}
    duplicate_keys = set()
    for path in primary + reviews:
        is_primary = path in primary
        key = (path.name.removesuffix(".result.json") if is_primary else path.name.rsplit(".review", 1)[0])
        try:
            # 用同一份原始字节解析结果并计算指纹，避免更正结果时混用两个版本。
            raw = path.read_bytes()
            order = by_file.get(path.name) if is_primary else None
            split_order = order and order.get("detail_format") == DETAIL_REFS
            doc = parse_agent_json(raw, unique=split_order)
            if not isinstance(doc, dict):
                raise ValueError(f"顶层必须是 JSON 对象（实际 {type(doc).__name__}）")
            request_sha = None
            if split_order:
                request = _request_path(results_dir, order)
                if request.is_symlink():
                    raise ValueError("补读请求不能是符号链接")
                if request.exists():
                    first = request.read_bytes()
                    doc = _join_followup(doc, order, first)
                    request_sha = hashlib.sha256(first).hexdigest()
            if is_primary and doc.get("schema") == INLINE_INPUT:
                doc = expand_inline_result(doc, order)
            elif (is_primary and by_file.get(path.name, {}).get("agent_input") == INLINE_INPUT
                  and "draft_key" not in doc and "draft" not in doc and "comparisons" in doc):
                raise ValueError(f'简短结果顶层须保留 "schema":"{INLINE_INPUT}"，请返回全部候选')
            draft_key = str(doc.get("draft_key") or doc.get("draft") or "").strip()
            if not draft_key:
                raise ValueError("缺 draft_key")
        except Exception as exc:
            errors.setdefault(key, []).append(f"{path.name}: JSON 解析失败（{exc}）")
            continue
        doc["_file"] = path.name
        doc["_sha256"] = hashlib.sha256(raw).hexdigest()
        doc["_request_sha256"] = request_sha
        # 完整格式也不能借其他文件名绕过本单首轮记录。
        if is_primary and draft_key != key and any(
                by_file.get(f"{k}.result.json", {}).get("detail_format") == DETAIL_REFS for k in (key, draft_key)):
            for affected in (key, draft_key):
                errors.setdefault(affected, []).append(f"{path.name}: 比较结果的 draft_key 与文件名不一致")
            continue
        if not is_primary:
            if draft_key != key:
                for affected in (key, draft_key):
                    errors.setdefault(affected, []).append(f"{path.name}: 复核的 draft_key 与文件名不一致")
                continue
            if draft_key in revs:
                errors.setdefault(draft_key, []).append(f"{path.name}: 同一草稿有多份复核结果，请保留本轮结果")
            revs.setdefault(draft_key, []).append(doc)
        elif draft_key in prim or draft_key in duplicate_keys:
            duplicate_keys.add(draft_key)
            prim.pop(draft_key, None)
            errors.setdefault(draft_key, []).append(
                f"{path.name}: 同一草稿 {draft_key} 有第二份 primary 结果；"
                "只允许一个规范结果文件，删掉重复/旧结果后重跑"
            )
        else:
            prim[draft_key] = doc
    return prim, revs, errors


# ---------------------------------------------------------------- 校验

def _text(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def validate_review(review):
    verdict = _text(review.get("verdict")).lower()
    issues = review.get("issues", [])
    if verdict not in ("confirm", "challenge", "challenged", "reject", "insufficient", "insufficient_evidence"):
        return ["复核 verdict 非法"]
    if not isinstance(review.get("false_merge_risk", False), bool):
        return ["复核 false_merge_risk 必须是布尔值"]
    if not isinstance(issues, list) or not all(_text(i) for i in issues):
        return ["复核 issues 必须是非空说明组成的列表"]
    suggestions = review.get("suggestions", [])
    if not isinstance(suggestions, list) or not all(_text(s) for s in suggestions):
        return ["复核 suggestions 必须是非空建议组成的列表"]
    if verdict != "confirm" or review.get("false_merge_risk"):
        if not issues and not _text(review.get("rationale")):
            return ["复核有异议但缺少依据"]
    return []


def _check_details(order, by_id, retry):
    """先校验详情引用和预算，再处理只凭根因与机制即可排除的候选。"""
    errors, missing = [], []
    _, files = candidate_inputs(order)
    used = 0
    for n, candidate in enumerate(order["candidates"], 1):
        item = by_id[str(candidate["id"])]
        ev = item.get("evidence") or {}
        kind = item["_classification"]
        size = len(files[f"{n}.json"])
        excluded = kind == "new_pattern" and ev.get("root_cause") == ev.get("mechanism") == "different"
        if "detail_ref" not in item:
            if excluded and all(v == "unknown" for k, v in ev.items() if k not in ("root_cause", "mechanism")):
                continue
            missing.append((n, item, size, excluded))
            continue
        if item["detail_ref"] != detail_ref(order, n):
            errors.append(f"候选 {n} 的 detail_ref 与本单详情不符，请核对序号和原文件")
            continue
        used += size
        if excluded:
            # 补读后也可用两项明确差异排除。未给出的轴只表示未知。
            item["evidence"] = {k: ev.get(k, "unknown") for k in VALID_AXES}
        elif not all(k in ev for k in VALID_AXES):
            errors.append(f"候选 {n} 补读后须填全七项 evidence")
        elif kind in (*MERGE_CLASSES, "variant") and any(
                ev[k] == "unknown" for k in ("root_cause", "mechanism", "fix")):
            errors.append(f"候选 {n} 的根因、机制或修复仍未知，请标 ambiguous 并说明缺口")
    if used > MAX_INPUT_CHARS:
        errors.append("本单候选详情超过补读上限，请核对实际派发范围")
    requested = []
    for n, item, size, excluded in missing:
        if excluded and used:
            # 已补读其他候选，不能再次索取详情。舍弃摘要以外的推断及其理由，交人核对。
            item["evidence"] = {k: item["evidence"][k] if k in ("root_cause", "mechanism")
                                else "unknown" for k in VALID_AXES}
            item["_summary_only"] = True
            item["rationale"] = "摘要显示根因和机制均不同，其他项未核实"
        elif item["_classification"] == "ambiguous" and used + size > MAX_INPUT_CHARS:
            item["_detail_omitted"] = True
        else:
            requested.append(n)
    if requested:
        if not used and not errors and retry is not None:
            # 宿主还能补读一次。按候选顺序分配额度，不能把超限文件列入实际发送清单。
            remaining = MAX_INPUT_CHARS
            for n in requested:
                size = len(files[f"{n}.json"])
                if size <= remaining:
                    retry.setdefault("need_details", []).append(n)
                    remaining -= size
                else:
                    retry.setdefault("unavailable_details", []).append(n)
        errors.append(f"候选 {requested} 缺少详情，不能凭摘要给出该结论")
    return errors


def validate_primary(order, doc, *, retry=None):
    errors = []
    if doc.get("comparisons") == [] and order.get("candidates") == []:
        # 无候选时保留单案例审核，但 aggregate 仍须判 ambiguous，交人决定。
        doc["_by_candidate"] = {}
        return []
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
        cmp = dict(cmp)  # 聚合只读校验过的副本，重复校验时仍能看到原始证据。
        cmp["candidate_case"] = cid
        cmp.pop("_guard", None)
        cmp.pop("_detail_omitted", None)
        cmp.pop("_summary_only", None)
        seen[cid] = cmp
        classification = _norm_classification(cmp.get("classification"))
        if classification not in VALID_CLASSIFICATIONS:
            errors.append(f"候选 `{cid}` 的 classification 非法：`{cmp.get('classification')}`")
        cmp["_classification"] = classification
        confidence = _norm_confidence(cmp.get("confidence"))
        if confidence not in VALID_CONFIDENCE:
            errors.append(f"候选 `{cid}` 的 confidence 非法：`{cmp.get('confidence')}`")
        cmp["_confidence"] = confidence
        if not _text(cmp.get("rationale")):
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
    if doc.get("candidate_case") not in (None, "") and _text(doc["candidate_case"]) not in allowed:
        errors.append("总评的候选不在工作单里")
    if "overall" in doc and _norm_classification(doc["overall"]) not in VALID_CLASSIFICATIONS:
        errors.append("总评的分类非法")
    gaps = doc.get("uncertainties", [])
    if not isinstance(gaps, list) or any(
        not isinstance(gap, dict) or not all(_text(gap.get(k)) for k in ("reason", "impact", "question"))
        for gap in gaps
    ):
        errors.append("uncertainties 必须逐项写明疑点及依据、影响和评审问题")
    if not errors and order.get("detail_format") in DETAIL_FORMATS and order.get("work_order_id"):
        errors.extend(_check_details(order, seen, retry))
    doc["_by_candidate"] = seen
    return errors


# ---------------------------------------------------------------- 聚合

def aggregate(order, doc, review_docs, meta):
    # 工作单顺序只用来打破平局，不能把检索分数当成同因证据。
    by_id = doc["_by_candidate"]
    comparisons = [by_id[str(c["id"])] for c in order["candidates"]]
    ignored = [i for i, c in enumerate(comparisons, 1) if c.get("_summary_only")]
    if not comparisons:
        return {"proposed_novelty": "ambiguous", "candidate_case": None, "confidence": "low",
                "review_required": True, "ambiguous": True, "uncertainties": [], "alternatives": [],
                "rationale": "没有可比对的候选", "review_reasons": ["无候选，请人工核对"]}
    apply_evidence_guard(comparisons)
    preferred = doc.get("candidate_case")
    gaps = [{k: _text(g[k]) for k in ("reason", "impact", "question")}
            for g in doc.get("uncertainties", [])]

    def rank(c):
        return (VALID_CONFIDENCE.index(c["_confidence"]),
                c["candidate_case"] != preferred, c["_classification"] not in MERGE_CLASSES)

    targets = sorted((c for c in comparisons if c["_classification"] in MERGE_CLASSES + ("variant",)),
                     key=rank)
    news = [c for c in comparisons if c["_classification"] == "new_pattern"]
    news.sort(key=rank)
    chosen = (targets or news or comparisons)[0]
    candidate = chosen["candidate_case"] if targets else None
    proposed = chosen["_classification"] if targets else "new_pattern"
    confidence = chosen["_confidence"]
    reason = chosen.get("_guard") or _text(chosen["rationale"])
    if not targets:
        ref = chosen["candidate_case"]
        if news:
            if not ignored and _norm_classification(doc.get("overall")) == "new_pattern" and _text(doc.get("rationale")):
                reason = _text(doc["rationale"])
            else:
                reason = f"与 {ref} 比对，{reason}"
        else:
            reason = f"暂按独立案例保留，尚不能并入 {ref}（{reason}）"
            confidence = "low"

    if proposed in MERGE_CLASSES and (chosen.get("evidence") or {}).get("fix") != "same":
        gaps.append({
            "reason": f"{candidate} 的根因与机制相同，但尚未核实修复措施是否适用。",
            "impact": "若修复措施不同，应改为补充变体。",
            "question": f"本次故障能否沿用 {candidate} 的修复措施？",
        })

    if len(targets) > 1:
        # 两个有同因/关联证据的去向会改变目标；补位的弱候选不参与竞争。
        peers = [c for c in targets if confidence == "low" or c["_confidence"] != "low"]
        if len(peers) > 1:
            names = "、".join(c["candidate_case"] for c in peers)
            gaps.append({
                "reason": "多个候选有依据：" + "；".join(
                    f"{c['candidate_case']}（{c['_classification']}）{c.get('_guard') or _text(c.get('rationale'))}"
                    for c in peers),
                "impact": f"改选其他候选会改变归属或处置方式，当前倾向 {candidate}。",
                "question": f"{names} 中哪一条能解释这次故障及适用条件？",
            })

    for c in comparisons:
        ev = c.get("evidence") or {}
        axes = (ev.get("root_cause"), ev.get("mechanism"))
        cid = c["candidate_case"]
        if c.get("_detail_omitted"):
            gaps.append({"reason": f"{cid} 的详情超出本次补读上限，尚未核对。",
                         "impact": "该候选可能影响判重或适用范围。",
                         "question": f"请核对 {cid} 的机制和处置是否适用。"})
            continue
        # 相关性来自因果证据或明确指向的候选，不按 unknown / low 计票。
        uncertain = c["_classification"] == "ambiguous"
        if uncertain and not (c is chosen or cid == preferred or "same" in axes
                              or (c.get("_guard") and c["_confidence"] != "low")):
            continue
        if (uncertain or (c is chosen and proposed == "new_pattern" and "different" not in axes)
                or (c["_classification"] == "new_pattern" and axes == ("same", "same"))):
            detail = c.get("_guard") or _text(c["rationale"])
            if axes == ("same", "same") and c["_classification"] == "new_pattern":
                detail = f"比对认为根因和机制相同，却建议另立案例（原比对记录：{detail}）"
            gaps.append({
                "reason": f"{cid} 的因果关系待核实（{detail}）",
                "impact": f"若该案例已覆盖故障，应改为由 {cid} 覆盖；若只适用部分条件，需限定范围。",
                "question": f"{cid} 的根因、失效机制和修复条件是否适用于这份草稿？",
            })

    for review in review_docs:
        confirmed = _text(review.get("verdict")).lower() == "confirm" and not review.get("false_merge_risk")
        if confirmed and not review.get("issues"):
            continue
        detail = "；".join(map(_text, review.get("issues", []))) or _text(review.get("rationale"))
        target = candidate or chosen["candidate_case"]
        gaps.append({
            "reason": detail,
            "impact": f"若 {target} 已覆盖故障则无需新增，条件不同时需限定范围或另立案例。",
            "question": f"现有证据能否支持沿用 {target} 的诊断和修复？",
        })
        if not confirmed and proposed in MERGE_CLASSES:
            reason = f"暂按独立案例保留，尚不能确认 {target} 已覆盖本次故障（{detail}）"
            proposed, candidate, confidence = "new_pattern", None, "low"

    reasons = [" ".join(g.values()) for g in gaps]
    if ignored:
        reasons.append(f"候选 {ignored} 未补读，已忽略根因和机制以外的判断，请核对排除依据")
    if not meta.get("authoritative") or not meta.get("fresh", True):
        reasons.append("快照非权威，不能据此升格")
    assessment = {
        "proposed_novelty": proposed,
        "candidate_case": candidate,
        "confidence": confidence,
        "ambiguous": bool(gaps),
        "uncertainties": gaps,
        # 复核仅确认原建议或提出文字建议时，不额外要求人工判重。分歧已在上方列入 reasons。
        "review_required": bool(proposed != "new_pattern" or confidence != "high" or reasons),
        "rationale": reason[:MAX_RATIONALE],
        "review_reasons": reasons,
        "alternatives": [
            {"candidate_case": c["candidate_case"], "classification": c["_classification"],
             "confidence": c["_confidence"], "rationale": _text(c["rationale"])[:800]}
            for c in comparisons if c["candidate_case"] != candidate
        ],
    }
    return assessment


# ---------------------------------------------------------------- 状态文档

def _first_case(path: Path, candidate_id=None):
    data = load_yaml(path)
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list) or not data["cases"]:
        return None
    if candidate_id is not None:
        return next((c for c in data["cases"] if isinstance(c, dict) and c.get("id") == candidate_id), None)
    first = data["cases"][0]
    return first if isinstance(first, dict) else None


def _matches_case(payload, case, metadata):
    # 双向比较。工作单多出原件没有的「观测」和少了诊断步骤一样会误导审核。
    body = {k: v for k, v in payload.items() if k not in metadata or k in case}
    return stable_sha(body) == stable_sha(json_case(case))


def validate_binding(order, meta, result, snapshot_root: Path, *, input_root=None, reviews=()):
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
    cases = []
    if draft_path.exists():
        try:
            first = _first_case(draft_path)
            cases = [first] if first else []
        except Exception as exc:
            errors.append(f"草稿读不出来：{exc}")
    else:
        errors.append(f"草稿文件不存在：{draft_path}")
    draft_case = cases[0] if cases else {}
    current_draft_sha = case_fingerprint(draft_case) if draft_case else None
    if not current_draft_sha:
        errors.append("草稿缺少可读的案例")
    elif current_draft_sha != draft.get("case_sha256"):
        errors.append(
            "草稿在生成工作单之后被改过（工作单 "
            f"{str(draft.get('case_sha256'))[:12]} ≠ 现状 {current_draft_sha[:12]}）"
        )

    # 旧工作单只有候选摘要。文件指纹一致也不能说明审核人看到了完整步骤。
    if order.get("schema") != SCHEMA_WORK_ORDER:
        errors.append("请重建含完整案例的工作单")
    texts = {}
    try:
        texts = source_texts(draft_path, draft_case)
    except (ValueError, OSError) as exc:
        errors.append(f"来源无法读取：{exc}")
    if draft.get("source_hashes") != source_hashes(texts):
        errors.append("复盘或来源材料已变化，请重建工作单")
    if not _matches_case(draft, draft_case, DRAFT_METADATA):
        errors.append("工作单中的草稿正文与文件不一致")

    candidate_bindings = []
    for cand in order.get("candidates") or []:
        rel = str(cand.get("file") or "")
        cpath = snapshot_root / rel
        try:
            ccase = _first_case(cpath, cand.get("id")) if cpath.is_file() else None
        except Exception as exc:
            errors.append(f"候选 {cand.get('id')} 读不出来：{exc}")
            continue
        if ccase is None:
            errors.append(f"候选 {cand.get('id')} 的内容在快照里读不到：{rel}")
            continue
        csha = canonical_content_sha(ccase)
        if cand.get("content_sha256") != csha or not _matches_case(
                cand, ccase, {"namespace", "file", "retrieval", "content_sha256"}):
            errors.append(f"候选 {cand.get('id')} 内容与工作单不一致")
        candidate_bindings.append({"id": str(cand.get("id")), "content_sha256": csha})

    work_id = work_order_id(order)
    if order.get("work_order_id") != work_id:
        errors.append("工作单内容已变化，请重建工作单")
    if "agent_input" in order and not errors:
        try:
            verify_agent_input(input_root, order, texts, work_id)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            errors.append(f"单稿输入校验失败：{exc}")
    expected = {"work_order_id": work_id, "snapshot_commit": meta.get("commit"),
                "draft_sha256": draft.get("case_sha256")}
    for response in [result, *reviews]:
        if response is None:
            continue
        for field, value in expected.items():
            if str(response.get(field) or "") != str(value or ""):
                errors.append(f"结果 {response.get('_file')} 的 {field} 与工作单不一致"
                              f"（结果 {str(response.get(field))[:16]}，期望 {str(value)[:16]}）")
    if result is not None:
        ids = result.get("candidate_ids")
        got_ids = sorted(str(x) for x in ids) if isinstance(ids, list) else []
        want_ids = sorted(str(c.get("id")) for c in order.get("candidates") or [])
        if got_ids != want_ids:
            errors.append(f"结果候选集与工作单不一致（结果 {got_ids}，工作单 {want_ids}）")

    return {
        "ok": not errors,
        "errors": errors,
        "draft_case": draft_case,
        "source_texts": texts,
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
        if not assessment["review_reasons"]:
            reason = aggregation_review_reason(assessment, reviewed=bool(review_docs))
            if reason:
                assessment["review_reasons"].append(reason)
    else:
        assessment = {
            "proposed_novelty": "ambiguous",  # 旧读侧的占位值，无有效建议
            "ambiguous": False,
            "uncertainties": [],
            "candidate_case": None,
            "confidence": "low",
            "review_required": True,
            "rationale": ("证据绑定失败：" if not binding_ok else "子 agent 结果未通过校验：")
                         + "；".join((binding.get("errors") or errors)[:5]),
            "review_reasons": (binding.get("errors") or errors)[:10],
            "alternatives": [],
        }

    # 因果判断针对草稿本身，独立于去重建议。缺证据仍能决定归档、暂缓或拒绝。
    valid_result = binding_ok and not errors
    review = doc.get("causal_review") if valid_result else None
    texts = binding.get("source_texts") or {}
    quote_issues = []
    case = binding.get("draft_case") or {}
    sources = case_sources(case, texts, [])
    if order.get("evidence_format") == LINE_REFS:
        review = resolve_evidence(review, sources)
    issues = review_issues(review, case, texts, quote_issues=quote_issues) if valid_result else []
    suggestions = link_reasons(review, "advisory")
    for second in review_docs if valid_result else ():
        suggestions.extend(f"复核：{s.strip()}" for s in second.get("suggestions", []))
        question = second.get("source_question", "")
        if not isinstance(question, str):
            issues.append("复核的 source_question 须用短句说明待确认事项，无疑点填空字符串")
        elif question.strip():
            assessment.setdefault("reviewer_questions", []).append(question.strip())
        gaps = second.get("causal_issues")
        if not isinstance(gaps, list):
            issues.append("复核未明确列出因果问题，请复核后填 causal_issues，无问题时填空数组")
        elif gaps:
            issues.extend(f"复核：{gap}" for gap in gaps)
        elif str(second.get("verdict") or "").strip().lower() in ("insufficient", "insufficient_evidence"):
            doubts = second.get("issues")
            candidate_doubt = isinstance(doubts, list) and any(isinstance(s, str) and s.strip() for s in doubts)
            if not candidate_doubt and not (isinstance(question, str) and question.strip()):
                reason = second.get("rationale") or "未说明缺哪项证据"
                issues.append(f"复核证据不足：{reason}。请在 causal_issues 或 issues 中注明具体缺口")
    assessment["causal_review"] = review
    assessment["source_hashes"] = source_hashes(texts)
    assessment["causal_issues"] = issues
    assessment["quote_issues"] = quote_issues
    # 工作单同时提供两类线索。需要确认的疑点由本地重算，不接受模型自行删除。
    if review:
        checks, hints = evidence_feedback(case, sources)
        if checks:
            assessment["evidence_questions"] = checks
        suggestions.extend(hints)
    questions = source_questions(assessment)
    assessment["causal_questions"] = questions
    assessment["causal_suggestions"] = list(dict.fromkeys(suggestions))
    # 引文定位、判重、评估有效性独立处理。没有因果意见时不填档位。
    assessment["causal_level"] = (
        "block" if issues else "review" if questions else "advisory" if suggestions else None
    )
    if issues or quote_issues or questions:
        assessment["review_required"] = True
        assessment["review_reasons"] = issues + quote_issues + questions + assessment["review_reasons"]

    result_hashes = [doc.get("_sha256")] if doc and doc.get("_sha256") else []
    if doc and doc.get("_request_sha256"):
        result_hashes.insert(0, doc["_request_sha256"])
    reviewer_hashes = [r.get("_sha256") for r in review_docs if r.get("_sha256")]
    assessment_id = None
    if binding_ok and not errors and meta.get("authoritative") is True and meta.get("fresh") is True:
        assessment_id = compute_assessment_id(
            commit=meta.get("commit"), draft_key=key,
            draft_sha=binding.get("draft_sha256") or "",
            source_sha=binding.get("source_sha256") or "",
            content_sha=binding.get("content_sha256") or "",
            candidate_bindings=binding.get("candidate_bindings") or [],
            result_hashes=result_hashes, reviewer_hashes=reviewer_hashes,
            evidence_questions=assessment.get("evidence_questions"),
        )

    human_ok = bool(
        human and assessment_id
        and human.get("assessment_id") == assessment_id
        and human.get("content_sha256") == (binding.get("content_sha256") or "")
    )
    stale_after_decision = bool(human and not human_ok)

    gate_reason = None
    if not binding_ok:
        gate_reason = "binding-mismatch"
    elif errors:
        gate_reason = "invalid-result"
    elif not assessment_id:
        gate_reason = "stale-snapshot"
    elif human and not human_ok:
        gate_reason = "approval-stale"
    elif human and human.get("decision") == "reject":
        gate_reason = "human-rejected"
    elif human and human.get("decision") == "defer":
        gate_reason = "deferred"
    elif issues and (not human or human.get("decision") in PROMOTING):
        gate_reason = "causal-review-required"
    elif quote_issues and (not human or human.get("decision") in PROMOTING):
        gate_reason = "quote-mismatch"
    elif assessment["proposed_novelty"] in MERGE_CLASSES + ("variant",) and not human:
        gate_reason = "pending-human-review"
    elif assessment["review_required"] and not human:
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

    return {
        "schema": SCHEMA_ASSESSMENT,
        "draft": key,
        "draft_case_id": draft.get("case_id"),
        "draft_category": draft.get("category"),
        "draft_file": draft.get("case_file"),
        "source_sha256": binding.get("source_sha256"),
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
                         else ("revalidation-needed" if stale_after_decision
                               else ("decided" if human else "pending-review"))),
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
            "binding_ok": binding_ok,
            "binding_errors": list(binding.get("errors") or []),
            "candidates": [str(c.get("id")) for c in order.get("candidates") or []],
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


def stable_view(doc):
    """幂等比较时忽略时间戳、历史和可从同一判重结果推导的展示说明。"""
    clone = json.loads(json.dumps(doc, ensure_ascii=False))
    clone.pop("assessed_at", None)
    clone.pop("history", None)
    if isinstance(clone.get("provenance"), dict):
        clone["provenance"].pop("recorded_at", None)
        a = clone.get("assessment")
        if isinstance(a, dict) and isinstance(a.get("review_reasons"), list):
            reason = aggregation_review_reason(a, reviewed=bool(clone["provenance"].get("reviewer_sha256")))
            # 因果缺口、引文错位和来源疑点在前，只去掉末尾完全一致的自动说明。
            if reason and a["review_reasons"][-1:] == [reason]:
                a["review_reasons"].pop()
    return clone


# ---------------------------------------------------------------- 报告 / marker

def print_report(doc, path):
    a = doc.get("assessment") or {}
    human = doc.get("human_decision") or {}
    gate = doc.get("promotion_gate") or {}
    print(f"\n案例草稿: {doc.get('draft')}（建议编号 {doc.get('draft_case_id') or '未填'}）")
    print(f"  对照的知识库版本: {doc.get('provenance', {}).get('compared_against_short')}"
          f" · {'版本已核对' if doc.get('provenance', {}).get('snapshot_fresh') else '版本可能已过期，请重新核对'}")
    print(f"  评估: {str(a.get('proposed_novelty')).upper()}"
          + (f"（候选 {a.get('candidate_case')}）" if a.get("candidate_case") else "")
          + f" · 置信度 {a.get('confidence')}"
          + (" · 需要人工复核" if a.get("review_required") else ""))
    print(f"  理由: {a.get('rationale')}")
    if a.get("causal_level"):
        print(f"  因果审核：{CAUSAL_LEVELS[a['causal_level']]}")
    for limit in source_limits(a.get("causal_review")):
        print(f"  材料局限（提示）: {limit}")
    if not a.get("causal_issues") and not a.get("quote_issues") and a.get("causal_review"):
        review = a["causal_review"]
        print(f"  来源核对: {review['coverage']['checked']}")
        print(f"  处置: {EFFECTS[review['fix_effect']['status']]}（{review['fix_effect']['reason']}）")
    for line in feedback_lines(a):
        print(f"  {line}")
    print(f"  审核决定: {human.get('decision') or '未决定'}"
          + (f"（{human.get('by')}）" if human.get("by") else ""))
    if gate.get("blocked_reason"):
        print(f"  暂不能入库（{gate['blocked_reason']}）")
    else:
        print("  可以继续检查入库条件，仍需人工审核。")
    print(f"  状态文件: {path}")
    if gate.get("blocked_reason") in ("invalid-result", "binding-mismatch"):
        print("  请核对工作单和审核结果，修正后重新记录。")
    elif a.get("causal_issues"):
        print("  补全证据后重跑 groom。当前只能暂缓、拒绝或只归档复盘。")
    elif a.get("quote_issues"):
        print("  请修正审核结果中的条目编号或引文后重新记录。")
    elif a.get("proposed_novelty") in MERGE_CLASSES:
        print("  可复核相似案例、补充证据、作为独立变体保留，或稍后处理。")
    elif a.get("proposed_novelty") == "variant":
        print("  可用整份草稿替换候选案例（先合并到草稿再评估）、单独保留，或稍后处理。")


def assessment_record(doc, submitted_case_id=None, target_ref=None, *, legacy=False):
    """复核和收尾共用这份本地评估数据。"""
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
    review = a.get("causal_review")
    causal_ok = (isinstance(review, dict) and review.get("schema") == REVIEW_SCHEMA
                 and a.get("causal_issues") == [] and not a.get("quote_issues"))
    if source_questions(a) and not (human_valid and human.get("decision") in PROMOTING):
        causal_ok = False
    if not legacy and human.get("decision") in PROMOTING and not causal_ok:
        human_valid = False
    decision = human.get("decision") if human_valid else "pending"
    candidate = human.get("candidate_case") if human_valid else a.get("candidate_case")
    return {
        "schema": "groom-pr/v2", "draft": doc.get("draft"),
        "case_id": doc.get("draft_case_id") or "",
        "submitted_case_id": submitted_case_id or doc.get("draft_case_id") or "",
        "category": doc.get("draft_category") or doc.get("category") or "",
        "assessed_commit": (doc.get("provenance") or {}).get("compared_against_commit"),
        **({"target_ref": target_ref} if target_ref else {}),
        "assessment_id": doc.get("assessment_id") or "",
        "assessed_content_sha256": binding.get("sha256") or "",
        "proposed_novelty": a.get("proposed_novelty") or "",
        "candidate_case": candidate or "", "human_decision": decision,
        **({} if legacy else {"causal_schema": REVIEW_SCHEMA,
                             "causal_review": "supported" if causal_ok else "unverified"}),
        "human_decision_assessment_id": human.get("assessment_id") if human_valid else "",
        "human_decision_content_sha256": human.get("content_sha256") if human_valid else "",
        "review_required": "true" if a.get("review_required") else "false",
        "approval_stale": "true" if human and not human_valid else "false",
    }


def pr_marker(doc, submitted_case_id=None, target_ref=None):
    """仅供旧 PR 与旧工具使用。"""
    record = assessment_record(doc, submitted_case_id, target_ref)
    return "\n".join(["<!-- groom-assessment", *(f"{k}: {v}" for k, v in record.items()), "-->"])


def main():
    ap = argparse.ArgumentParser(description="记录 Agent Groom 评估（校验 + 保守聚合 + 本地状态）")
    ap.add_argument("--snapshot", default=None, help="groom_snapshot.py --json 的 meta")
    ap.add_argument("--work-orders", default=None, help="groom_candidates.py 生成的工作单")
    ap.add_argument("--results-dir", default=None, help="子 agent 结果目录（*.result.json / *.review*.json）")
    ap.add_argument("--draft-key", default=None, help="指定草稿 key")
    ap.add_argument("--prepare-followup", type=Path, metavar="FILE",
                    help="保存首轮原始补读请求，输出应发回同一会话的消息")
    ap.add_argument("--submitted-case-id", default=None,
                    help="--pr-marker 时最终提交的 case id（升格时改了 id 就填这里）")
    ap.add_argument("--pr-marker", action="store_true", help="仅供旧 PR 工具使用。新 PR 用 groom_recheck.py --draft-key 在本地复核")
    ap.add_argument("--json", action="store_true", help="输出机器可读摘要")
    ap.add_argument("--report", action="store_true", help="打印逐草稿的人读报告")
    args = ap.parse_args()

    if args.prepare_followup:
        if not (args.work_orders and args.results_dir and args.draft_key) or args.pr_marker:
            ap.error("--prepare-followup 需要 --work-orders / --results-dir / --draft-key")
        try:
            print(prepare_followup(Path(args.work_orders), Path(args.results_dir), args.draft_key,
                                   args.prepare_followup.read_bytes()))
        except FileExistsError:
            ap.error("本单已有首轮请求，请勿重复补读或覆盖原始回答")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            ap.error(str(exc))
        return 0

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
        if (doc.get("human_decision") or {}).get("decision") in PROMOTING and doc.get("human_decision_valid"):
            draft = next((d for d in find_drafts(inbox) if d.key == args.draft_key), None)
            if not draft:
                print("找不到审核过的草稿，不能生成入库标记", file=sys.stderr)
                return 3
            issue = promotion_issue(doc, draft.case_path, _first_case(draft.case_path) or {})
            if issue:
                print(issue, file=sys.stderr)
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

    prim, revs, load_errors = load_results(Path(args.results_dir), orders)
    inbox = shared_inbox(Path(meta["repo"]))
    by_key = {str(o["draft"]["draft_key"]): o for o in orders}
    if len(by_key) != len(orders):
        ap.error("工作单包含重复的草稿键，请重新生成")
    snapshot_root = Path(meta.get("worktree") or "")

    summaries, written, unchanged = [], [], []
    any_failure = False
    drafts = {d.key: d for d in find_drafts(inbox)}
    for key, order in by_key.items():
        doc = prim.get(key)
        # 只把与本草稿有关的读取错误带进来：结果目录里别的草稿坏了，不应污染这一份。
        input_errors = load_errors.get(key, [])
        errors = list(input_errors)
        retry = {}
        if doc is None:
            errors = errors or ["没有收到该草稿的比对结果"]
        else:
            errors += validate_primary(order, doc, retry=retry)
        review_docs = revs.get(key, [])
        binding = validate_binding(order, meta, doc, snapshot_root, reviews=review_docs,
                                   input_root=Path(args.work_orders).parent / "agents")
        if binding["ok"] and key in drafts:
            binding["source_sha256"] = draft_source_sha(drafts[key])
        for result in [doc or {}, *review_docs]:
            if result.get("error") or result.get("ok") is False:
                errors.append("比对或复核报告执行失败，请修复后重跑")
            if not isinstance(result.get("agent", {}), dict):
                errors.append("agent 必须是对象")
                result.pop("agent", None)
        for review in review_docs:
            errors += validate_review(review)
        if input_errors:
            binding["ok"] = False
            binding["errors"].extend(input_errors)
        if not binding["ok"]:
            errors = list(binding["errors"]) + errors

        existing = {}
        path = assessment_path(inbox, key)
        if path.exists():
            try:
                existing = load_assessment(inbox, key)
            except Exception as exc:
                # 半份/损坏的旧状态：留档再重写，不静默覆盖掉唯一副本
                backup = path.with_suffix(path.suffix + f".corrupt-{now_iso().replace(':', '')}")
                try:
                    path.replace(backup)
                except OSError:
                    pass
                errors.append(f"旧状态解析失败，已备份到 {backup.name}（{exc}）")
                existing = {}

        if errors:
            any_failure = True
        new_doc = build_assessment(order, doc or {}, review_docs, meta, existing, errors, binding)
        if existing and stable_view(existing) == stable_view(new_doc):
            unchanged.append(key)
            summaries.append({"draft": key, "state": "unchanged",
                              "assessment": new_doc["assessment"],
                              "human_decision": new_doc.get("human_decision"),
                              "gate": new_doc.get("promotion_gate")})
        else:
            write_assessment(inbox, key, new_doc)
            written.append(key)
            summaries.append({"draft": key, "state": "written",
                              "path": str(assessment_path(inbox, key)),
                              "assessment": new_doc["assessment"],
                              "human_decision": new_doc.get("human_decision"),
                              "gate": new_doc.get("promotion_gate")})
        if retry and binding["ok"] and len(errors) == 1:
            summaries[-1].update(retry)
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
            inline = by_key[s["draft"]].get("agent_input") == INLINE_INPUT
            gate = s["gate"].get("blocked_reason")
            # 摘要只展示判重条件，不带来源原文和模型的自由文本。
            reason = aggregation_review_reason(a) if inline and gate == "pending-human-review" else ""
            print(f"  - {s['draft']}: {a.get('proposed_novelty')}"
                  + (f"/{a.get('confidence')} {gate or 'allow'}"
                     f" 因果 {len(a['causal_issues'])} 引文 {len(a['quote_issues'])}" if inline else "")
                  + (f" · 因果审核：{CAUSAL_LEVELS[a['causal_level']]}" if a.get("causal_level") else "")
                  + (f" → {a.get('candidate_case')}" if a.get("candidate_case") and not reason else "")
                  + (f"（{reason or '需复核'}）" if a.get("review_required") else "")
                  + ("" if s["state"] == "written" else "（未变）"))
            if s.get("need_details"):
                request = json.dumps({"need_details": s["need_details"]}, separators=(",", ":"))
                print(f"    此稿若尚未补读，按 {request} 一次附上本单详情后重新记录")
            if s.get("unavailable_details"):
                print(f"    候选 {s['unavailable_details']} 的详情超限，请告知比较者不可用，标 ambiguous 交人核对")
        if load_errors:
            messages = [msg for group in load_errors.values() for msg in group]
            print("  ⚠ 结果目录有读取问题：" + "；".join(messages[:3]))
    return 2 if any_failure else 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
