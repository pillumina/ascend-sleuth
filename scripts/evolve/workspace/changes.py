# -*- coding: utf-8 -*-
"""ChangeView：候选节点、来源覆盖与 Diff 的只读组装。

节点身份是 ``runId/arm/nativeKind/nativeId``；原生 ID 原样保留，父节点只在本
运行内解析。没有完整内容时只展示原始 patch 或明确缺失，不用当前工作树补历史。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .change_diff import diff_set, parse_unified, side_by_side, unified_diff
from .change_sources import discover_changes
from .context import Workspace, WorkspaceError


def _all_nodes(view: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [node for run in view["runs"] for node in run["nodes"]]


def _find(view: Dict[str, Any], node_id: str) -> Dict[str, Any]:
    for node in _all_nodes(view):
        if node["nodeId"] == node_id:
            return node
    raise WorkspaceError("E_NODE", f"候选节点不存在：{node_id}")


def _run_of(view: Dict[str, Any], node: Dict[str, Any]) -> Dict[str, Any]:
    for run in view["runs"]:
        if run["runId"] == node["runId"]:
            return {**run, "nodes": [n for n in run["nodes"] if n.get("arm") == node.get("arm")]}
    raise WorkspaceError("E_NODE", "候选所属运行不存在")


def _seed_of(run: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    seeds = [node for node in run["nodes"] if node.get("isSeed")]
    if seeds:
        return seeds[0]
    roots = [node for node in run["nodes"] if not node.get("parentId")]
    return roots[0] if roots else None


def _select(ws: Workspace, experiment_id: str = "") -> Dict[str, Any]:
    view = discover_changes(ws, experiment_id)
    for run in view["runs"]:
        run["timeline"] = [{"at": node.get("at"), "nodeId": node["nodeId"],
                            "status": node.get("status")}
                           for node in sorted(run["nodes"], key=lambda item: item.get("at") or "")]
    return view


def build_view(ws: Workspace, experiment_id: str = "") -> Dict[str, Any]:
    view = _select(ws, experiment_id)
    nodes = _all_nodes(view)
    selected = []
    for node in nodes:
        if node.get("decision") in ("accept", "reject"):
            selected.append({"nodeId": node["nodeId"], "decision": node["decision"]})
    view["gate"] = {
        "accepted": [item for item in selected if item["decision"] == "accept"],
        "rejected": [item for item in selected if item["decision"] == "reject"],
        "note": "这里只读记录里的 Gate decision；搜索 selected 与平台合并都不等于 Gate accept。",
    }
    return view


def node_detail(ws: Workspace, node_id: str, experiment_id: str = "") -> Dict[str, Any]:
    view = _select(ws, experiment_id)
    node = _find(view, node_id)
    run = _run_of(view, node)
    parent = next((item for item in run["nodes"]
                   if item["nativeId"] == node.get("parentId")), None)
    seed = _seed_of(run)
    return {
        "schema": "rsi-change-detail-v1",
        "node": node,
        "run": {"runId": run["runId"], "source": run["source"],
                "nodeCount": len(run["nodes"])},
        "parent": {"nodeId": parent["nodeId"], "nativeId": parent["nativeId"]} if parent else None,
        "seed": {"nodeId": seed["nodeId"], "nativeId": seed["nativeId"]} if seed else None,
        "gaps": list(node.get("gaps") or []) + (
            [] if parent or not node.get("parentId") else
            [{"code": "parent_missing", "detail": "父节点不在当前可读记录里"}]),
        "statuses": {
            "search": node.get("status") or None,
            "gate": node.get("decision") or None,
            "release": None,
            "platform": None,
        },
        "notes": ["评分与反馈原样返回；连续分数不强制转换成 0/1。",
                  "raw ID、Parent、时间与来源都保留原值；缺失字段为 null。"],
    }


def _content_for(node: Optional[Dict[str, Any]]) -> Optional[str]:
    return node.get("content") if isinstance(node, dict) else None


def summary_view(ws: Workspace, experiment_id: str = "") -> Dict[str, Any]:
    """给 Observatory/列表用的轻量视图：不返回候选全文与完整 patch。"""
    view = build_view(ws, experiment_id)
    for run in view["runs"]:
        run["nodes"] = [{
            key: value for key, value in node.items()
            if key not in ("content", "recordedDiff", "snapshots")
        } for node in run["nodes"]]
    return view


def diff_view(ws: Workspace, node_id: str, against: str = "parent",
              mode: str = "unified", experiment_id: str = "") -> Dict[str, Any]:
    view = _select(ws, experiment_id)
    node = _find(view, node_id)
    run = _run_of(view, node)
    if against == "recorded":
        raw = node.get("recordedDiff")
        if not raw:
            return {"schema": "rsi-change-diff-v1", "available": False,
                    "reason": "记录里没有原始 diff 或候选内容", "gaps": [
                        {"code": "diff_missing", "detail": "没有可展示的原始 patch"}]}
        kind = node.get("recordedDiffKind")
        if kind == "unified":
            parsed = parse_unified(raw)
            return {
                "schema": "rsi-change-diff-v1", "available": True,
                "against": "recorded", "mode": "unified",
                "source": "captured_or_declared_unified",
                "files": parsed["files"], "truncated": parsed["truncated"],
                "complete": parsed["complete"],
                "gaps": ([] if parsed["complete"] else
                         [{"code": "diff_truncated", "detail": "原始 diff 被截断，不能当作完整内容"}]),
            }
        return {
            "schema": "rsi-change-diff-v1", "available": False,
            "against": "recorded", "reason": "记录里保存的是完整内容或二进制，不是可解析的统一 diff",
            "rawKind": kind,
            "gaps": [{"code": "recorded_not_unified",
                      "detail": "原始记录未捕获统一 diff；需要完整前后内容才能计算"}],
        }
    if against not in ("parent", "seed"):
        raise WorkspaceError("E_ARGS", "against 必须是 parent/seed/recorded")
    if against == "parent":
        reference = next((item for item in run["nodes"]
                          if item["nativeId"] == node.get("parentId")), None)
        ref_label = "parent"
    else:
        reference = _seed_of(run)
        ref_label = "seed"
    if reference is None:
        return {"schema": "rsi-change-diff-v1", "available": False,
                "against": against,
                "reason": ("没有 Parent 记录" if against == "parent" else "没有 Seed 内容"),
                "gaps": [{"code": ( "parent_missing" if against == "parent" else "seed_missing"),
                          "detail": "无法计算累计/增量 Diff"}]}
    before = _content_for(reference)
    after = _content_for(node)
    if before is None or after is None:
        return {"schema": "rsi-change-diff-v1", "available": False,
                "against": against,
                "reason": "缺少完整的前后内容；不使用当前工作树或原始 patch 冒充",
                "gaps": [{"code": "content_missing",
                          "detail": f"{ref_label} 或候选没有完整内容"}]}
    path = (node.get("files") or ["candidate"])[0]
    if mode == "side":
        side = side_by_side(before, after, path)
        return {"schema": "rsi-change-diff-v1", "available": True,
                "against": against, "mode": "side", "path": path,
                "reference": reference["nodeId"], "rows": side["rows"],
                "truncated": side["truncated"],
                "gaps": [] if not side["truncated"] else
                [{"code": "diff_truncated", "detail": "超大内容只展示前 4000 行"}]}
    unified = unified_diff(before, after, path)
    files = [unified]
    return {"schema": "rsi-change-diff-v1", "available": True,
            "against": against, "mode": "unified", "path": path,
            "reference": reference["nodeId"], "files": files,
            "unified": unified["unified"],
            "additions": unified["additions"], "deletions": unified["deletions"],
            "contentDigest": diff_set({path: before}, {path: after})["contentDigest"],
            "truncated": unified["truncated"],
            "gaps": [] if not unified["truncated"] else
            [{"code": "diff_truncated", "detail": "超大内容只展示前 1.5MB"}]}
