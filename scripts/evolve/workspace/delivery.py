# -*- coding: utf-8 -*-
"""显式 PR 关联与只读平台状态：不自动创建、不批准、不合并。

关联必须由用户给出 repo + PR number；刷新只查询 GitHub，不按标题/分支/时间猜。
状态快照写进 RSIStore 的 archive 事件（rsi-store-v1），旧事件不改。
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from .context import Workspace, WorkspaceError

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
DELIVERY_SCHEMA = "rsi-delivery-v1"
MAX_CONTENT = 200_000


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _gh(args: List[str], timeout: int = 30) -> str:
    try:
        proc = subprocess.run(["gh", *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout,
                              check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise WorkspaceError("E_GH", f"gh 调用失败：{exc}") from exc
    if proc.returncode != 0:
        raise WorkspaceError(
            "E_GH", f"gh {' '.join(args[:4])} 失败：{(proc.stderr or proc.stdout).strip()[:400]}")
    return proc.stdout


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise WorkspaceError("E_GH_JSON", f"平台返回不是 JSON：{exc}") from exc


def _pages(args: List[str]) -> List[Dict[str, Any]]:
    data = _json(_gh([*args, "--paginate", "--slurp"]))
    if not isinstance(data, list):
        return []
    out = []
    for page in data:
        if isinstance(page, list):
            out.extend(item for item in page if isinstance(item, dict))
        elif isinstance(page, dict):
            out.append(page)
    return out


def _validate(repo: str, number: int) -> Tuple[str, int]:
    if not REPO_RE.match(str(repo)):
        raise WorkspaceError("E_ARGS", "repo 必须是 owner/name")
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        raise WorkspaceError("E_ARGS", "PR number 必须是正整数")
    return repo, number


def _path_for_url(path: str) -> str:
    # 只做路径段需要的百分号编码；不引入网络库，也不拼接 shell。
    return (str(path).replace("%", "%25").replace(" ", "%20")
            .replace("#", "%23").replace("?", "%3F"))


def _check_name(check: Dict[str, Any]) -> str:
    return str(check.get("name") or check.get("context") or "check")
    return str(check.get("name") or check.get("context") or "check")


def github_snapshot(repo: str, number: int,
                    query: Optional[Callable[[str, int], Dict[str, Any]]] = None,
                    fetch_contents: bool = False,
                    content_paths: Optional[List[str]] = None) -> Dict[str, Any]:
    """查询一个 PR 的只读快照。``query`` 仅用于测试注入。"""
    repo, number = _validate(repo, number)
    errors: List[str] = []
    if query is not None:
        snapshot = query(repo, number)
        if not isinstance(snapshot, dict):
            raise WorkspaceError("E_GH_JSON", "测试查询没有返回对象")
        snapshot.setdefault("schema", DELIVERY_SCHEMA)
        snapshot.setdefault("fetched_at", _now())
        snapshot.setdefault("errors", errors)
        return snapshot
    pr = _json(_gh(["api", f"repos/{repo}/pulls/{number}"]))
    if not isinstance(pr, dict):
        raise WorkspaceError("E_GH_JSON", "PR 响应不是对象")
    head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
    base = pr.get("base") if isinstance(pr.get("base"), dict) else {}
    files = []
    try:
        files = _pages(["api", f"repos/{repo}/pulls/{number}/files?per_page=100"])
    except WorkspaceError as exc:
        errors.append(str(exc))
    reviews = []
    try:
        reviews = _pages(["api", f"repos/{repo}/pulls/{number}/reviews?per_page=100"])
    except WorkspaceError as exc:
        errors.append(str(exc))
    checks: List[Dict[str, Any]] = []
    if head.get("sha"):
        try:
            data = _json(_gh(["api", f"repos/{repo}/commits/{head['sha']}/check-runs?per_page=100"]))
            checks = (data.get("check_runs") or []) if isinstance(data, dict) else []
        except WorkspaceError as exc:
            errors.append(str(exc))
    truncation = []
    clean_files = []
    for item in files:
        patch = item.get("patch")
        if patch is None:
            truncation.append(item.get("filename"))
        clean_files.append({
            "filename": item.get("filename"), "status": item.get("status"),
            "additions": item.get("additions"), "deletions": item.get("deletions"),
            "changes": item.get("changes"), "sha": item.get("sha"),
            "previous_filename": item.get("previous_filename"),
            "patch": patch, "patchTruncated": patch is None,
        })
    review_rows = [{
        "id": item.get("id"), "user": (item.get("user") or {}).get("login"),
        "state": item.get("state"), "submitted_at": item.get("submitted_at"),
        "commit_id": item.get("commit_id"),
    } for item in reviews]
    check_rows = [{
        "name": _check_name(item), "status": item.get("status"),
        "conclusion": item.get("conclusion"), "head_sha": item.get("head_sha"),
        "started_at": item.get("started_at"), "completed_at": item.get("completed_at"),
        "url": item.get("html_url") or item.get("details_url"),
    } for item in checks]
    contents: Dict[str, Any] = {}
    if fetch_contents and content_paths:
        for path in content_paths[:10]:
            entry = {"base": None, "head": None}
            for side, ref in (("base", base.get("sha")), ("head", head.get("sha"))):
                if not ref:
                    continue
                try:
                    text = _gh(["api", "-H", "Accept: application/vnd.github.raw",
                                f"repos/{repo}/contents/{_path_for_url(path)}?ref={ref}"])
                    entry[side] = {"sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                                   "bytes": len(text.encode("utf-8"))}
                except WorkspaceError as exc:
                    errors.append(str(exc))
            contents[path] = entry
    return {
        "schema": DELIVERY_SCHEMA,
        "repo": repo, "number": number,
        "url": pr.get("html_url"), "title": pr.get("title"),
        "state": pr.get("state"), "draft": pr.get("draft"),
        "merged": bool(pr.get("merged")), "mergeable": pr.get("mergeable"),
        "base": {"ref": base.get("ref"), "sha": base.get("sha")},
        "head": {"ref": head.get("ref"), "sha": head.get("sha")},
        "merge_commit_sha": pr.get("merge_commit_sha"),
        "created_at": pr.get("created_at"), "updated_at": pr.get("updated_at"),
        "merged_at": pr.get("merged_at"),
        "files": clean_files, "reviews": review_rows, "checks": check_rows,
        "contents": contents,
        "complete": {"files": not truncation, "reviews": not any("reviews" in e for e in errors),
                     "checks": not any("check-runs" in e for e in errors)},
        "truncatedFiles": truncation,
        "errors": errors, "fetched_at": _now(), "source": "github_api",
    }


def _stored(ws: Workspace, node_id: str) -> List[Dict[str, Any]]:
    rows = []
    try:
        events = ws.store().read(kind="archive")
    except Exception:
        return rows
    for event in events:
        data = event.get("data") or {}
        delivery = data.get("delivery")
        if isinstance(delivery, dict) and (delivery.get("candidate") or {}).get("nodeId") == node_id:
            rows.append({"event": event, "delivery": delivery})
    return rows


def delivery_for(ws: Workspace, node_id: str) -> Dict[str, Any]:
    rows = _stored(ws, node_id)
    if not rows:
        return {"schema": DELIVERY_SCHEMA, "candidate": node_id, "linked": False,
                "reason": "没有显式关联的 PR 记录；不会按标题或时间推断"}
    latest = rows[-1]
    snapshot = latest["delivery"].get("snapshot") or {}
    return {"schema": DELIVERY_SCHEMA, "candidate": node_id, "linked": True,
            "link": latest["delivery"].get("link"),
            "snapshot": snapshot or None,
            "checked_at": snapshot.get("fetched_at"),
            "history": len(rows), "eventId": latest["event"].get("event_id")}


def link_delivery(ws: Workspace, node_id: str, repo: str, number: int,
                  experiment_id: str = "", url: str = "") -> Dict[str, Any]:
    from .changes import node_detail
    detail = node_detail(ws, node_id, experiment_id)
    node = detail["node"]
    repo, number = _validate(repo, number)
    if not node.get("content"):
        raise WorkspaceError("E_NO_CONTENT",
                             "候选没有完整内容，不能建立可校验的 PR 关联")
    link = {"repo": repo, "number": number,
            "url": url or f"https://github.com/{repo}/pull/{number}",
            "linked_at": _now()}
    try:
        from .changes import diff_view
        base_diff = diff_view(ws, node_id, "parent", "unified", experiment_id)
        if base_diff.get("available"):
            first = (base_diff.get("files") or [{}])[0]
            link["testedBaseSha256"] = first.get("before_sha256")
    except WorkspaceError:
        link["testedBaseSha256"] = None
    link["testedHeadContentSha256"] = node.get("contentSha256")
    record = {
        "schema": DELIVERY_SCHEMA,
        "candidate": {"nodeId": node_id, "nativeId": node["nativeId"],
                      "runId": node["runId"], "arm": node["arm"],
                      "contentSha256": node.get("contentSha256"),
                      "files": node.get("files") or []},
        "experimentId": experiment_id or node.get("experimentId"),
        "link": link,
        "snapshot": None,
    }
    event = ws.store().append("archive", {"delivery": record},
                              experiment_id=record["experimentId"] or None,
                              proposal_id=node["nativeId"] or None)
    return {"linked": True, "candidate": node_id, "eventId": event.get("event_id"),
            "link": link}


def refresh_delivery(ws: Workspace, node_id: str,
                     query: Optional[Callable[[str, int], Dict[str, Any]]] = None,
                     fetch_contents: bool = True) -> Dict[str, Any]:
    current = delivery_for(ws, node_id)
    if not current.get("linked"):
        raise WorkspaceError("E_NO_LINK", "先显式关联一个已有 PR")
    link = current["link"]
    from .changes import node_detail
    detail = node_detail(ws, node_id)
    node = detail["node"]
    paths = node.get("files") or []
    try:
        snapshot = github_snapshot(link["repo"], link["number"], query=query,
                                   fetch_contents=fetch_contents, content_paths=paths)
        status = "fresh"
    except WorkspaceError as exc:
        previous = current.get("snapshot") or {}
        snapshot = dict(previous)
        snapshot["errors"] = list(previous.get("errors") or []) + [str(exc)]
        snapshot["stale"] = True
        snapshot["fetched_at"] = previous.get("fetched_at")
        status = "stale"
    previous_head = ((current.get("snapshot") or {}).get("head") or {}).get("sha")
    result_consistency = consistency(node, snapshot, link, previous_head=previous_head)
    record = {
        "schema": DELIVERY_SCHEMA,
        "candidate": {"nodeId": node_id, "nativeId": node["nativeId"],
                      "runId": node["runId"], "arm": node["arm"],
                      "contentSha256": node.get("contentSha256"),
                      "files": paths},
        "experimentId": current.get("experimentId") or node.get("experimentId"),
        "link": link, "snapshot": snapshot,
    }
    event = ws.store().append("archive", {"delivery": record},
                              experiment_id=record["experimentId"] or None,
                              proposal_id=node["nativeId"] or None)
    return {"refreshed": status == "fresh", "stale": status != "fresh",
            "candidate": node_id, "eventId": event.get("event_id"),
            "snapshot": snapshot, "consistency": result_consistency}


def consistency(node: Dict[str, Any], snapshot: Dict[str, Any],
                tested: Optional[Dict[str, Any]] = None,
                previous_head: Optional[str] = None) -> Dict[str, Any]:
    """判断被测内容是否仍覆盖 PR 当前 head；只做确定性比较。"""
    if not snapshot or snapshot.get("stale"):
        return {"level": "unknown", "reason": "没有当前平台快照", "checks": []}
    head_sha = (snapshot.get("head") or {}).get("sha")
    checks = []
    pr_files = {item.get("filename"): item for item in snapshot.get("files") or []}
    node_files = set(node.get("files") or [])
    if not node_files:
        return {"level": "unknown", "reason": "候选没有文件路径", "checks": []}
    contents = snapshot.get("contents") or {}
    matching = []
    base_changed = False
    for path in node_files:
        entry = contents.get(path)
        if not entry or not entry.get("head"):
            checks.append({"code": "content_not_fetched", "path": path,
                           "level": "manual", "detail": "平台未返回文件内容，无法核验"})
            continue
        # 候选内容摘要与 PR head 原始内容摘要不同即视为不覆盖。
        if entry["head"].get("sha256") == node.get("contentSha256"):
            matching.append(path)
        else:
            checks.append({"code": "content_mismatch", "path": path,
                           "level": "error", "detail": "PR head 内容与候选内容不一致"})
        expected_base = (tested or {}).get("testedBaseSha256")
        if expected_base and entry.get("base") and entry["base"].get("sha256") != expected_base:
            base_changed = True
            checks.append({"code": "base_changed", "path": path,
                           "level": "warn",
                           "detail": "候选内容相同，但 PR base 与验证时 base 不一致；需要重跑验证"})
    extra = sorted(set(pr_files) - node_files)
    if extra:
        checks.append({"code": "pr_extra_files", "level": "warn",
                       "detail": "PR 修改了候选未验证的文件：" + "、".join(extra[:10])})
    head_changed = bool(previous_head and head_sha and previous_head != head_sha)
    if head_changed:
        checks.append({"code": "head_changed", "level": "warn",
                       "detail": "PR head 已变化；旧验证结论不覆盖当前 head，需要重查"})
    if len(matching) != len(node_files):
        level = "error" if any(c["level"] == "error" for c in checks) else "manual"
        return {"level": level, "reason": "候选内容未完全覆盖当前 PR", "checks": checks}
    head_reviews = [item for item in snapshot.get("reviews") or []
                    if item.get("commit_id") == head_sha]
    head_checks = [item for item in snapshot.get("checks") or []
                   if item.get("head_sha") == head_sha]
    if not head_checks:
        checks.append({"code": "ci_unknown", "level": "manual",
                       "detail": "没有当前 head 的 CI 记录"})
    return {
        "level": ("revalidate" if (base_changed or head_changed) else
                  "verified" if not extra else "warn"),
        "reason": ("候选内容与 PR head 一致，但 base/head 变了" if (base_changed or head_changed) else
                   "候选内容与 PR head 一致" if not extra else "内容一致，但 PR 含额外文件"),
        "checks": checks,
        "headSha": head_sha,
        "reviewCountAtHead": len(head_reviews),
        "checkCountAtHead": len(head_checks),
        "match": not (base_changed or head_changed),
    }
