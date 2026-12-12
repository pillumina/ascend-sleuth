# -*- coding: utf-8 -*-
"""样本检查：只做确定性可判的部分，判不了的一律标成需人工确认。

这里不重算样本质量分，也不改样本状态。每条问题都带「怎么处理」，因为工作区的
读者要的是下一步动作，不是错误码。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from .context import Workspace, WorkspaceError, sha256_text


def _raw_sample(ws: Workspace, sample_id: str) -> Tuple[Dict[str, Any], str]:
    store = ws.sample_store()
    path = store.path_for(sample_id)
    if not path.is_file():
        path = store.core_path_for(sample_id)
    if not path.is_file():
        raise WorkspaceError("E_SAMPLE_NOT_FOUND", f"样本文件不存在：{sample_id}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise WorkspaceError("E_SAMPLE_BAD", f"{sample_id} 的样本文件不是对象")
    return raw, ws.rel(path)


def _input_text(raw: Dict[str, Any]) -> str:
    payload = raw.get("input") or {}
    parts = []
    for key in ("title", "phenomenon", "body", "environment"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
    return "\n".join(parts)


def _norm(text: str) -> str:
    return " ".join(text.split()).strip()


def _check(check_id: str, level: str, title: str, detail: str, advice: str,
           sample_ids: Optional[List[str]] = None,
           evidence: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    return {"id": check_id, "level": level, "title": title, "detail": detail,
            "advice": advice, "sampleIds": sample_ids or [],
            "evidence": evidence or []}


def inspect_dataset(ws: Workspace, selection: Dict[str, List[str]],
                    target: str = "", algorithm: str = "") -> Dict[str, Any]:
    if not isinstance(selection, dict):
        raise WorkspaceError("E_ARGS", "selection 必须是 角色→样本 id 列表 的对象")
    roles: Dict[str, List[str]] = {}
    for role, ids in selection.items():
        if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
            raise WorkspaceError("E_ARGS", f"selection.{role} 必须是字符串列表")
        roles[str(role)] = list(dict.fromkeys(ids))

    seen: Dict[str, List[str]] = {}
    for role, ids in roles.items():
        for sample_id in ids:
            seen.setdefault(sample_id, []).append(role)

    checks: List[Dict[str, Any]] = []
    items: List[Dict[str, Any]] = []
    raws: Dict[str, Dict[str, Any]] = {}
    missing: List[str] = []
    for sample_id in sorted(seen):
        try:
            raw, path = _raw_sample(ws, sample_id)
        except (WorkspaceError, yaml.YAMLError, OSError) as exc:
            missing.append(sample_id)
            items.append({"id": sample_id, "error": str(exc)})
            continue
        raws[sample_id] = raw
        expected = raw.get("expected") or {}
        provenance = raw.get("provenance") or {}
        input_text = _input_text(raw)
        items.append({
            "id": sample_id,
            "path": path,
            "roles": seen[sample_id],
            "status": raw.get("status"),
            "origin": raw.get("origin"),
            "purpose": raw.get("purpose"),
            "objectType": raw.get("object_type"),
            "nonDiagnostic": bool(raw.get("non_diagnostic")),
            "source": raw.get("source"),
            "title": str((raw.get("input") or {}).get("title") or "")
                     or str((raw.get("input") or {}).get("phenomenon") or "")[:120],
            "hasGroundTruth": bool(str(expected.get("resolution") or "").strip()),
            "groundTruthConfidence": str(expected.get("confidence")
                                         or provenance.get("confidence") or ""),
            "expectedPreview": str(expected.get("resolution") or "")[:400],
            "inputPreview": input_text[:600],
            "inputDigest": sha256_text(_norm(input_text)),
            "evidenceCase": str((raw.get("input") or {}).get("evidence", {}).get("case") or "")
                          if isinstance((raw.get("input") or {}).get("evidence"), dict) else "",
            "reportRef": str(provenance.get("report_ref") or ""),
            "contentLength": len(input_text),
        })

    if missing:
        checks.append(_check(
            "dataset.unreadable", "error", "有样本读不出",
            "以下样本文件缺失或 YAML 非法：" + "、".join(missing),
            "在样本库里确认这些 id 是否还在；缺失就重新选，格式错就先修 YAML。",
            missing))

    total = len(items)
    role_counts = {role: len(ids) for role, ids in roles.items()}
    checks.append(_check(
        "dataset.count", "info", "已选样本",
        f"共 {total} 条，按角色：" + "、".join(
            f"{role} {count}" for role, count in role_counts.items() if count) or "未分配角色",
        "数量只说明选了多少；是否够判定要看同一角色下的样本能否覆盖要验证的问题。"))

    overlap = {sample_id: where for sample_id, where in seen.items() if len(where) > 1}
    if overlap:
        checks.append(_check(
            "dataset.role_overlap", "error", "样本被同时分到多个角色",
            "；".join(f"{sample_id}：{'、'.join(where)}" for sample_id, where in overlap.items()),
            "实验 spec 会拒绝同一个样本出现在两个角色。决定它属于哪一边，再从另一边移除。",
            sorted(overlap)))

    field_errors = []
    for item in items:
        if "error" in item:
            continue
        raw = raws[item["id"]]
        payload = raw.get("input") or {}
        has_input = any(isinstance(payload.get(key), str) and payload[key].strip()
                        for key in ("phenomenon", "title", "body"))
        if not has_input:
            field_errors.append(item["id"] + "：input 里没有 phenomenon/title/body")
        if not str((raw.get("expected") or {}).get("resolution") or "").strip():
            field_errors.append(item["id"] + "：expected.resolution 为空")
    if field_errors:
        checks.append(_check(
            "dataset.required_fields", "error", "必要字段缺失",
            "；".join(field_errors[:12]) + ("…" if len(field_errors) > 12 else ""),
            "缺 input 的样本无法复现问题；缺 expected.resolution 的样本不能当评估读数。"
            "用 evolve.py sample set-answer 补答案，或换一条样本。",
            sorted({row.split("：", 1)[0] for row in field_errors})))

    by_digest: Dict[str, List[str]] = {}
    for item in items:
        if "error" in item:
            continue
        by_digest.setdefault(item["inputDigest"], []).append(item["id"])
    dup_groups = [ids for ids in by_digest.values() if len(ids) > 1]
    if dup_groups:
        checks.append(_check(
            "dataset.duplicate_content", "warn", "输入内容重复",
            "内容归一后相同的样本组：" + "；".join("、".join(ids) for ids in dup_groups),
            "重复样本会在评分里被计两次，抬高或拉低分数。保留一条，或说明它们是不同环境下的两次观测。",
            [sid for ids in dup_groups for sid in ids]))

    purposes = {}
    for item in items:
        if "error" not in item:
            purposes.setdefault(str(item.get("purpose") or ""), []).append(item["id"])
    risky = []
    for role in ("train", "dev"):
        for sample_id in roles.get(role) or []:
            item = next((row for row in items if row["id"] == sample_id), None)
            if item and item.get("purpose") in ("test", "evaluation"):
                risky.append(f"{sample_id}（{item['purpose']} → {role}）")
    if risky:
        checks.append(_check(
            "dataset.purpose_split", "warn", "用途与角色不一致",
            "；".join(risky),
            "purpose 为 test/evaluation 的样本通常留给最终判定；放进 train/dev 会让搜索看见本应留出的样本。"
            "确认之后改角色，或换样本。",
            [row.split("（", 1)[0] for row in risky]))

    test_used = []
    for role, ids in roles.items():
        for sample_id in ids:
            item = next((row for row in items if row["id"] == sample_id), None)
            if role not in ("independent_eval", "audit") and item and item.get("purpose") in ("test", "regression"):
                test_used.append(sample_id)
    if test_used:
        checks.append(_check(
            "dataset.test_exposure", "error", "受保护样本进入搜索角色",
            "以下 test/regression 用途样本被选进搜索：" + "、".join(test_used),
            "将受保护样本从搜索角色移除；独立复评应使用单独的复评入口，不修改用途来解除保护。",
            test_used))

    gt_rows = [row for row in items if "error" not in row]
    no_gt = [row["id"] for row in gt_rows if not row["hasGroundTruth"]]
    low_conf = [row["id"] for row in gt_rows
                if row["hasGroundTruth"]
                and row["groundTruthConfidence"] not in ("maintainer-reviewed",)]
    if no_gt:
        checks.append(_check(
            "dataset.ground_truth_missing", "error", "没有 ground truth",
            "以下样本 expected.resolution 为空：" + "、".join(no_gt),
            "没有标准答案就只能看格式，不能判断对错。补答案或换样本。", no_gt))
    if low_conf:
        checks.append(_check(
            "dataset.ground_truth_confirm", "manual", "ground truth 需要人工确认",
            "以下样本有答案，但置信度不是 maintainer-reviewed：" + "、".join(low_conf),
            "有字段不代表答案正确。让维护者复核一遍，或在结论里把这条样本标成未复核。",
            low_conf))

    if gt_rows:
        conf_count: Dict[str, int] = {}
        for row in gt_rows:
            key = row["groundTruthConfidence"] or "未标注"
            conf_count[key] = conf_count.get(key, 0) + 1
        checks.append(_check(
            "dataset.ground_truth_field", "info", "答案字段与置信度",
            "；".join(f"{key} {count} 条" for key, count in sorted(conf_count.items())),
            "置信度来自样本文件；它记录的是谁复核过，不是本轮实验的验证结果。"))

    no_evidence = [row["id"] for row in gt_rows
                   if not row["evidenceCase"] and not row["reportRef"] and not row.get("source")]
    if no_evidence:
        checks.append(_check(
            "dataset.evidence_ref", "warn", "没有原始证据引用",
            "以下样本既没有 evidence.case，也没有 provenance.report_ref 与 source：" + "、".join(no_evidence),
            "没有来源就无法回查结论是否被修改过。补 source 或 report_ref，再用于判定。",
            no_evidence))

    bad_refs = []
    for row in gt_rows:
        ref = row.get("reportRef")
        if not ref:
            continue
        path = Path(ref)
        candidate = path if path.is_absolute() else ws.root / path
        if not candidate.is_file():
            bad_refs.append(f"{row['id']} → {ref}")
    if bad_refs:
        checks.append(_check(
            "dataset.evidence_path", "warn", "证据引用指向不存在的文件",
            "；".join(bad_refs),
            "来源文件可能被移动或改名。修 report_ref 或去掉这条引用，不要把失效引用当成有效证据。",
            [row.split(" →", 1)[0] for row in bad_refs]))

    incompatible = []
    for row in gt_rows:
        if row.get("nonDiagnostic"):
            incompatible.append(f"{row['id']}：non_diagnostic=true")
        elif row.get("objectType") and target and target == "knowledge" \
                and row["objectType"] == "diagnosis":
            continue
    if incompatible:
        checks.append(_check(
            "dataset.eval_compat", "warn", "样本类型与目标不匹配",
            "；".join(incompatible),
            "non_diagnostic 样本不参与诊断判定；换一条，或确认当前算法确实能消费它。",
            [row.split("：", 1)[0] for row in incompatible]))

    try:
        policy = ws.policy()
        minimum = int((policy.get("samples") or {}).get("field_eval") or 0)
    except Exception:
        minimum = 0
    eval_count = len(roles.get("eval") or [])
    if minimum and eval_count and eval_count < minimum:
        checks.append(_check(
            "dataset.min_samples", "warn", "评估样本少于判定所需",
            f"评估样本 {eval_count} 条，policy.samples.field_eval 要求 {minimum} 条。",
            "这个规模只能得到 exploratory 结论，不能 accept。加样本，或把目的写成探索。"))

    checks.append(_check(
        "dataset.leakage_isolation", "manual", "答案隔离与可见范围无法由程序判定",
        "样本文件把 input 与 expected 放在同一份 YAML 里；agent 读文件时两者都可能进入上下文。",
        "执行时只把 input 交给被评对象，expected 由独立判分者持有；"
        "如果做不到，就在结论里标明判定者可能看过答案。"))
    checks.append(_check(
        "dataset.role_visibility", "manual", "搜索可见数据与最终测试的边界",
        "程序只能确认 test 用途样本没有进入搜索角色，无法确认执行时 agent 是否真的没有读取测试答案。",
        "在 Experiment Protocol 里写明禁止读取的路径，并在执行包中让判分与搜索使用不同目录。"))

    checks.append(_check(
        "dataset.duplicate_id", "info", "样本 id 唯一性",
        f"本次选择里 {total} 个 id，" + ("没有重复。" if not overlap else "有跨角色重复。"),
        "同一样本库内的全局重复会由样本读取器报错；本项只覆盖本次选择。"))

    level_rank = {"error": 0, "warn": 1, "manual": 2, "info": 3}
    checks.sort(key=lambda row: (level_rank.get(row["level"], 9), row["id"]))
    summary = {
        "total": total,
        "byRole": role_counts,
        "byPurpose": purposes,
        "errors": sum(1 for row in checks if row["level"] == "error"),
        "warnings": sum(1 for row in checks if row["level"] == "warn"),
        "manual": sum(1 for row in checks if row["level"] == "manual"),
    }
    return {"schema": "rsi-dataset-check-v1", "items": items, "checks": checks,
            "summary": summary,
            "verdict": ("有错误" if summary["errors"] else
                        "有需要确认的项" if (summary["warnings"] or summary["manual"])
                        else "未发现问题"),
            "notes": ["本检查不判定数据质量合格；判不了的项标为需人工确认。",
                      "样本目录不同不代表数据没有重叠；重叠按内容摘要与证据引用检查。"]}
