# -*- coding: utf-8 -*-
"""候选来源适配：把 Archive、Loop State、RSIStore 统一成只读节点。

不恢复算法、不调用模型、不执行 action。只读当前运行目录与既有记录；来源格式
不认识时返回 gaps，不猜字段。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .context import Workspace
from .change_diff import classify_recorded

MAX_CONTENT = 200_000


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                rows.append(value)
    except (OSError, UnicodeDecodeError):
        return []
    return rows


def _text(value: Any, limit: int = MAX_CONTENT) -> Tuple[Optional[str], bool]:
    if value is None:
        return None, False
    if not isinstance(value, str):
        try:
            value = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            value = str(value)
    return (value[:limit], True) if len(value) > limit else (value, False)


def _files(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [str(item) for item in value if isinstance(item, str) and item.strip()]
    return []


def _content_of(row: Dict[str, Any]) -> Tuple[Optional[str], str, List[str]]:
    """从 Proposal 行取候选内容；返回 (content, sourceKind, files)。"""
    artifact = row.get("artifact") if isinstance(row.get("artifact"), dict) else {}
    raw = artifact.get("diff")
    kind = classify_recorded(raw)["kind"]
    files = _files(artifact.get("files")) or _files((row.get("draft") or {}).get("change", {}).get("files"))
    if kind == "content":
        return str(raw), "artifact_content", files
    if kind == "binary":
        return None, "artifact_binary", files
    return None, ("artifact_unified" if kind == "unified" else "missing"), files


def _snapshot_content(snapshot: Dict[str, Any]) -> Tuple[Optional[str], List[str]]:
    files = snapshot.get("files")
    if isinstance(files, dict) and files:
        path = next(iter(files))
        value = files[path]
        if isinstance(value, str):
            return value, list(files)
    text = snapshot.get("text") or snapshot.get("skill")
    if isinstance(text, str) and text:
        return text, []
    return None, []


def _node(run_id: str, arm: str, kind: str, native_id: str, row: Dict[str, Any],
          content: Optional[str], files: List[str], source: Dict[str, Any],
          parent: Optional[str] = None, is_seed: bool = False,
          snapshots: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    truncated = bool(row.get("_truncated"))
    scores = row.get("scores") if isinstance(row.get("scores"), dict) else {}
    feedback = row.get("feedback") if isinstance(row.get("feedback"), dict) else {}
    artifact = row.get("artifact") if isinstance(row.get("artifact"), dict) else {}
    return {
        "nodeId": f"{run_id}/{arm}/{kind}/{native_id}",
        "runId": run_id,
        "arm": arm,
        "nativeKind": kind,
        "nativeId": native_id,
        "parentId": parent,
        "isSeed": is_seed,
        "target": row.get("target") or artifact.get("target") or "",
        "component": row.get("component") or "",
        "summary": row.get("summary") or "",
        "expected": row.get("expected") or "",
        "evidence": row.get("evidence") if isinstance(row.get("evidence"), list) else [],
        "files": files,
        "content": content,
        "contentTruncated": truncated,
        "contentSha256": _sha(content) if content is not None else None,
        "recordedDiff": artifact.get("diff") if isinstance(artifact.get("diff"), str) else None,
        "recordedDiffKind": classify_recorded(artifact.get("diff"))["kind"],
        "capture": artifact.get("capture") if isinstance(artifact.get("capture"), dict) else None,
        "verifiedDiff": artifact.get("verified_diff"),
        "baseRev": (row.get("candidate") or {}).get("base_rev") if isinstance(row.get("candidate"), dict) else artifact.get("base_rev"),
        "scores": scores,
        "feedback": feedback,
        "feedbackDetails": None,
        "regression": row.get("regression") if isinstance(row.get("regression"), dict) else None,
        "costs": row.get("costs") if isinstance(row.get("costs"), dict) else (
            row.get("cost") if isinstance(row.get("cost"), dict) else None),
        "status": row.get("status") or "",
        "decision": row.get("decision"),
        "conclusionRef": row.get("conclusion_ref"),
        "rolledBack": bool(row.get("rolled_back")),
        "at": row.get("at") or "",
        "snapshotCount": len(snapshots or []),
        "snapshots": snapshots or [],
        "source": source,
        "gaps": [],
    }


def _proposal_nodes(ws: Workspace, run_dir: Path) -> List[Dict[str, Any]]:
    files = sorted(run_dir.glob("proposals*.jsonl"))
    if not files:
        return []
    # 同一 id 可能在同一文件里有候选/评估多条快照；按 at 保留顺序。
    rows: List[Dict[str, Any]] = []
    for file in files:
        for row in _read_jsonl(file):
            row["_file"] = str(file.relative_to(ws.base)) if file.is_relative_to(ws.base) else str(file)
            rows.append(row)
    by_id: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        native_id = str(row.get("id") or "")
        if not native_id:
            continue
        by_id.setdefault(native_id, []).append(row)
    nodes: List[Dict[str, Any]] = []
    content_by_id: Dict[str, Optional[str]] = {}
    for native_id, snapshots in by_id.items():
        snapshots.sort(key=lambda item: str(item.get("at") or ""))
        latest = snapshots[-1]
        content, source_kind, files = _content_of(latest)
        content_by_id[native_id] = content
        parent = str(latest.get("parent") or "") or None
        node = _node(
            run_dir.name, "", "proposal", native_id, latest, content, files,
            {"kind": "proposal_archive", "file": latest.get("_file") or "",
             "snapshots": len(snapshots),
             "contentSource": source_kind},
            parent=parent, is_seed=not parent and native_id in ("P-0001", "c0"),
            snapshots=[{"at": item.get("at"), "status": item.get("status"),
                        "decision": item.get("decision"),
                        "scores": item.get("scores") or {}} for item in snapshots])
        state = _read_json(run_dir / "state.json")
        if isinstance(state, dict) and not node.get("baseRev"):
            node["baseRev"] = state.get("base_revision")
        report = ((state or {}).get("reports") or {}).get(native_id) if isinstance(state, dict) else None
        if isinstance(report, dict):
            if isinstance(report.get("feedback"), dict):
                node["feedback"] = {**node["feedback"], **report["feedback"]}
            if isinstance(report.get("details"), dict):
                node["feedbackDetails"] = {str(k): str(v)
                                           for k, v in report["details"].items()}
            if isinstance(report.get("regression"), dict):
                node["regression"] = report["regression"]
        if content is None:
            node["gaps"].append({"code": "content_missing",
                                 "detail": "Archive 只有 diff 文本，没有完整候选内容"})
        nodes.append(node)
    return nodes


def _loop_nodes(ws: Workspace, state_path: Path, _raw=None, _arm="", _run="") -> List[Dict[str, Any]]:
    raw = _read_json(state_path) if _raw is None else _raw
    if not isinstance(raw, dict):
        return []
    if raw.get("state_schema") == "rsi-experiment-v1":
        nodes = []
        run_id = str(raw.get("run_id") or state_path.parent.name)
        for result in raw.get("arm_results") or []:
            native = result.get("loop_state")
            if isinstance(native, dict):
                nodes.extend(_loop_nodes(ws, state_path, native, result.get("arm") or "", run_id))
        active = raw.get("loop")
        if isinstance(active, dict):
            arms = (raw.get("spec") or {}).get("arms") or []
            index = raw.get("arm_index", 0)
            arm = arms[index].get("name", "") if index < len(arms) else ""
            nodes.extend(_loop_nodes(ws, state_path, active.get("state"), arm, run_id))
        return nodes
    state = raw.get("loop", {}).get("state") if isinstance(raw.get("loop"), dict) else raw
    if not isinstance(state, dict):
        return []
    schema = str(state.get("state_schema") or "")
    run_id = _run or state_path.parent.name
    candidates = state.get("candidates")
    rows: List[Dict[str, Any]] = []
    kind = "candidate"
    if schema.endswith("gepa-v1") or schema == "agent-gepa-v1":
        kind = "gepa_candidate"
        rows = candidates if isinstance(candidates, list) else []
    elif schema.endswith("skillopt-fast-v1"):
        kind = "skillopt_candidate"
        history = state.get("history")
        rows = history if isinstance(history, list) else []
        extra = []
        if isinstance(state.get("candidate"), dict):
            extra.append(state["candidate"])
        if isinstance(state.get("incumbent"), dict):
            extra.append(state["incumbent"])
        rows = rows + extra
    elif schema == "reapo-v1":
        kind = "reapo_candidate"
        rows = candidates if isinstance(candidates, list) else []
    else:
        return []
    nodes: List[Dict[str, Any]] = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        native_id = str(row.get("id") or "")
        if not native_id or native_id in seen:
            continue
        seen.add(native_id)
        content, files = _snapshot_content(row)
        if not files and row.get("component"):
            files = [str(row["component"])]
        parent = str(row.get("parent") or "") or None
        node = _node(run_id, _arm, kind, native_id, row, content, files or ([row["component"]] if row.get("component") else []),
                     {"kind": "loop_state", "schema": schema,
                      "file": str(state_path.relative_to(ws.base)) if state_path.is_relative_to(ws.base) else str(state_path)},
                     parent=parent, is_seed=not parent)
        if content is None:
            node["gaps"].append({"code": "content_missing", "detail": "State 该候选没有完整文本"})
        nodes.append(node)
    if kind == "skillopt_candidate" and state.get("rejected"):
        for node in nodes:
            node["gaps"].append({"code": "history_may_be_bounded",
                                 "detail": "SkillOpt rejected memory 有上限，历史拒绝候选可能已被淘汰"})
    return nodes


def _store_nodes(ws: Workspace) -> List[Dict[str, Any]]:
    nodes: List[Dict[str, Any]] = []
    try:
        events = ws.store().read(kind="proposal")
    except Exception:
        return []
    for event in events:
        data = event.get("data") or {}
        row = data.get("proposal")
        if not isinstance(row, dict):
            continue
        native_id = str(row.get("id") or event.get("proposal_id") or "")
        if not native_id:
            continue
        experiment_id = str(event.get("experiment_id") or "")
        content, source_kind, files = _content_of(row)
        node = _node(
            f"store:{experiment_id or 'unbound'}", "", "stored_proposal", native_id,
            row, content, files,
            {"kind": "rsi_store", "eventId": event.get("event_id"),
             "experimentId": experiment_id, "contentSource": source_kind},
            parent=str(row.get("parent") or "") or None, is_seed=False)
        if content is None:
            node["gaps"].append({"code": "content_missing",
                                 "detail": "事件只有声明/捕获 diff，没有完整候选内容"})
        nodes.append(node)
    return nodes


def _run_bindings(ws: Workspace) -> Dict[str, List[str]]:
    bindings: Dict[str, List[str]] = {}
    for path in sorted([*ws.base.glob("*/recorded.json"), *ws.base.glob("workspace/runs/*/recorded.json")]):
        data = _read_json(path)
        if not isinstance(data, dict):
            continue
        experiment_id = str(data.get("experiment_id") or "")
        if experiment_id:
            bindings.setdefault(experiment_id, []).append(path.parent.name)
    return bindings


def discover_changes(ws: Workspace, experiment_id: str = "") -> Dict[str, Any]:
    """返回所有可获取候选；experiment_id 给定时附上可确认的运行绑定。"""
    runs: List[Dict[str, Any]] = []
    seen = set()

    for run_dir in sorted(ws.base.iterdir()) if ws.base.is_dir() else []:
        if not run_dir.is_dir():
            continue
        nodes = _proposal_nodes(ws, run_dir)
        if nodes:
            run = {"runId": run_dir.name, "source": "proposal_archive",
                   "nodes": nodes, "gaps": []}
            runs.append(run)
            seen.add(run_dir.name)

    for state_path in sorted(ws.base.glob("*/state.json")):
        if state_path.parent.name in seen:
            continue
        nodes = _loop_nodes(ws, state_path)
        if nodes:
            run = {"runId": state_path.parent.name, "source": "loop_state",
                   "nodes": nodes, "gaps": []}
            runs.append(run)
            seen.add(state_path.parent.name)

    for state_path in sorted([*ws.base.glob("workspace/packages/*/state.json"), *ws.base.glob("workspace/runs/*/state.json")]):
        if state_path.parent.name in seen:
            continue
        nodes = _loop_nodes(ws, state_path)
        if nodes:
            runs.append({"runId": nodes[0]["runId"], "source": "loop_state",
                         "nodes": nodes, "gaps": []})
            seen.add(state_path.parent.name)

    store_nodes = _store_nodes(ws)
    if store_nodes:
        runs.append({"runId": "store", "source": "rsi_store",
                     "nodes": store_nodes, "gaps": []})

    bindings = _run_bindings(ws)
    bound_runs = bindings.get(experiment_id, []) if experiment_id else []
    if experiment_id:
        # store 事件按 experiment id 绑定；archive 由 recorded.json 绑定。
        for run in runs:
            if run["runId"] in bound_runs:
                for node in run["nodes"]:
                    node["experimentId"] = experiment_id
            elif run["runId"] == "store":
                for node in run["nodes"]:
                    if node["source"].get("experimentId") == experiment_id:
                        node["experimentId"] = experiment_id

    if experiment_id:
        filtered = []
        for run in runs:
            if run["runId"] == "store":
                run["nodes"] = [
                    node for node in run["nodes"]
                    if node["source"].get("experimentId") == experiment_id
                ]
            elif run["runId"] not in bound_runs:
                continue
            if run["nodes"]:
                filtered.append(run)
        runs = filtered
    total = sum(len(run["nodes"]) for run in runs)
    gaps = []
    if experiment_id and not bound_runs and not any(
            node.get("experimentId") == experiment_id for run in runs for node in run["nodes"]):
        gaps.append({"code": "no_candidate_binding",
                     "detail": "没有找到该实验的运行绑定；候选可能已丢失或从未记录"})
    for run in runs:
        for node in run["nodes"]:
            if node["parentId"] and node["parentId"] not in {
                    item["nativeId"] for item in run["nodes"]}:
                node["gaps"].append({"code": "parent_missing",
                                     "detail": f"父节点 {node['parentId']} 不在同一运行里"})
            if not node["scores"]:
                node["gaps"].append({"code": "scores_missing", "detail": "没有评分记录"})
    return {
        "schema": "rsi-changes-v1",
        "experimentId": experiment_id,
        "runs": runs,
        "bindings": bindings,
        "coverage": {
            "runs": len(runs),
            "nodes": total,
            "withContent": sum(1 for run in runs for node in run["nodes"]
                               if node["content"] is not None),
            "withParent": sum(1 for run in runs for node in run["nodes"] if node["parentId"]),
            "bound": bool(bound_runs),
        },
        "gaps": gaps,
        "notes": ["coverage 只表示本次能读到的记录，不代表算法曾产生的全部候选。",
                  "State 种群可能已被裁剪；Archive 同一 ID 的多条快照保留在 snapshots。",
                  "搜索 selected/accepted 不是正式 Gate accept。"],
    }
