# -*- coding: utf-8 -*-
"""材料状态：把算法声明与本次草稿对照，算出每类材料当前处于什么状态。

状态词与需求里的一致：已准备 / 需要人工确认 / 缺失 / 可从已有材料转换 /
运行中自动生成 / 当前算法不支持。状态由确定性规则给出，不靠推测。
"""

from __future__ import annotations

from typing import Any, Dict, List

from .context import Workspace, WorkspaceError

STATUS_LABELS = {
    "prepared": "已准备",
    "confirm": "需要人工确认",
    "missing": "缺失",
    "convertible": "可从已有材料转换",
    "generated": "运行中自动生成",
    "unsupported": "当前算法不支持",
    "optional": "可选，未准备",
}


def material_status(ws: Workspace, descriptor: Any, draft: Dict[str, Any],
                    dataset: Dict[str, Any]) -> Dict[str, Any]:
    selection = draft.get("samples") or {}
    if not isinstance(selection, dict):
        selection = {}
    seed = draft.get("seed") or {}
    extra = draft.get("materials") or {}
    rows: List[Dict[str, Any]] = []
    counts = {key: 0 for key in STATUS_LABELS}

    for material in descriptor.materials:
        status = "missing"
        detail = ""
        next_action = material.missing_action
        if material.id == "seed":
            if material.state == "unsupported":
                status = "unsupported"
            elif seed.get("path") or seed.get("text") or seed.get("rev"):
                status = "prepared"
                detail = seed.get("path") or ("内联文本" if seed.get("text") else "")
            elif material.state == "optional":
                status = "optional"
            else:
                from .seeds import list_candidates
                candidates = list_candidates(ws, limit=1)
                status = "convertible" if candidates else "missing"
                detail = "运行时目录里有历史候选可直接选。" if candidates else ""
        elif material.role in ("train", "dev", "eval", "audit") or material.id in (
                "train", "dev", "eval", "audit"):
            ids = selection.get(material.id) or []
            if ids:
                status = "prepared"
                detail = f"{len(ids)} 条"
                next_action = ""
            elif material.state in ("required",):
                status = "missing"
            elif material.state == "optional":
                status = "optional"
            else:
                status = material.state
        elif material.id == "evaluator":
            target = draft.get("target") or ""
            try:
                from ..evaluations.registry import get_eval_profile
                from ..targets.registry import TARGETS
                spec = TARGETS.get(target)
                profile = get_eval_profile(spec.eval_profile_id) if spec else None
            except Exception:
                profile = None
            if profile is not None and profile.implemented:
                status = "prepared"
                detail = profile.id
                next_action = ""
            elif profile is not None:
                status = "missing"
                detail = f"{profile.id} 未实现"
                next_action = "换一个已实现评测面的 target，或先补 evaluator。"
            else:
                status = "missing"
                detail = "没有选 target"
        elif material.id == "optimizer":
            status = "confirm"
            detail = "由驱动会话执行"
            next_action = "确认执行会话能完成这类动作；不能时搜索会停在评估动作。"
        elif material.state == "generated":
            status = "generated"
            detail = "运行中产生"
            next_action = ""
        elif material.state == "unsupported":
            status = "unsupported"
        elif material.state == "confirm":
            status = "confirm"
        elif material.state == "optional":
            status = "optional"

        if material.id in extra:
            supplied = extra[material.id]
            if isinstance(supplied, dict) and (supplied.get("path") or supplied.get("value")
                                               or supplied.get("ids")):
                status = "prepared"
                detail = str(supplied.get("path") or supplied.get("value")
                             or f"{len(supplied.get('ids') or [])} 条")
            elif isinstance(supplied, str) and supplied.strip():
                status = "prepared"
                detail = supplied

        if status in ("prepared", "optional", "generated", "unsupported"):
            next_action = ""
        counts[status] = counts.get(status, 0) + 1
        row = material.to_dict()
        row.update({"status": status, "statusLabel": STATUS_LABELS.get(status, status),
                    "statusDetail": detail, "nextAction": next_action})
        rows.append(row)

    blocked = [row for row in rows
               if row["status"] in ("missing",) and row["state"] == "required"]
    pending = counts.get("confirm", 0)
    if blocked:
        verdict = f"缺 {len(blocked)} 类必需材料"
    elif pending:
        verdict = f"{pending} 类需要人工确认"
    elif counts.get("convertible"):
        verdict = f"{counts['convertible']} 类可从已有材料转换"
    else:
        verdict = "没有缺失项"
    summary = {
        "total": len(rows),
        "counts": {key: count for key, count in counts.items() if count},
        "blocked": len(blocked),
        "pending": pending,
        "ready": not blocked,
        "verdict": verdict,
    }
    return {"schema": "rsi-materials-v1", "materials": rows, "summary": summary,
            "notes": ["状态按本次草稿与当前检出计算；缺材料时不要生成执行包。",
                      "「运行中自动生成」的材料不需要提前准备成数据集。"]}
