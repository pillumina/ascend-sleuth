# -*- coding: utf-8 -*-
"""候选修改的只读 Diff：只在拿到完整前后内容时计算，不用当前工作树补历史。

输入是文件级内容对（``before`` / ``after``）；``None`` 表示新增或删除。原始记录里的
patch 可以单独展示，但要标明是声明内容、捕获 diff 还是不可判定。
"""

from __future__ import annotations

import difflib
import hashlib
from typing import Any, Dict, List, Optional, Tuple

MAX_TEXT = 1_500_000
MAX_ROWS = 4000


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _looks_binary(data: bytes) -> bool:
    return b"\x00" in data[:8192]


def _text(value: Optional[str], limit: int = MAX_TEXT) -> Tuple[str, bool]:
    if value is None:
        return "", False
    text = value if isinstance(value, str) else str(value)
    if len(text) > limit:
        return text[:limit], True
    return text, False


def classify_recorded(raw: Any) -> Dict[str, Any]:
    """判断原始 artifact.diff 是统一 diff、完整内容还是不可判定。"""
    if not isinstance(raw, str) or not raw.strip():
        return {"kind": "missing", "reason": "记录里没有 diff/内容"}
    head = "\n".join(raw.splitlines()[:5])
    if "diff --git " in head or head.startswith("--- ") or "\n+++ " in head:
        return {"kind": "unified", "reason": "记录里是统一 diff"}
    if raw.startswith("\x00") or "\x00" in raw[:1024]:
        return {"kind": "binary", "reason": "记录以二进制/NUL 开头"}
    return {"kind": "content", "reason": "记录看起来是完整内容，不是 diff"}


def unified_diff(before: Optional[str], after: Optional[str], path: str,
                 context: int = 3) -> Dict[str, Any]:
    before_text, before_truncated = _text(before)
    after_text, after_truncated = _text(after)
    before_lines = before_text.splitlines(keepends=True) if before is not None else []
    after_lines = after_text.splitlines(keepends=True) if after is not None else []
    fromfile = "/dev/null" if before is None else "a/" + path
    tofile = "/dev/null" if after is None else "b/" + path
    lines = list(difflib.unified_diff(
        before_lines, after_lines, fromfile=fromfile, tofile=tofile, n=context,
        lineterm="\n"))
    text = "".join(lines)
    additions = sum(1 for line in lines if line.startswith("+")
                    and not line.startswith("+++"))
    deletions = sum(1 for line in lines if line.startswith("-")
                    and not line.startswith("---"))
    return {
        "path": path,
        "unified": text,
        "additions": additions,
        "deletions": deletions,
        "binary": False,
        "truncated": before_truncated or after_truncated,
        "change": ("added" if before is None else
                   "deleted" if after is None else "modified"),
        "before_sha256": _sha(before_text) if before is not None else None,
        "after_sha256": _sha(after_text) if after is not None else None,
        "patch_id": patch_id(text),
    }


def binary_diff(before: Optional[bytes], after: Optional[bytes], path: str,
                mode: str = "") -> Dict[str, Any]:
    before_bytes = before or b""
    after_bytes = after or b""
    return {
        "path": path,
        "unified": (f"Binary files a/{path} and b/{path} differ\n"
                    if before is not None and after is not None else
                    f"Binary file {path} added/deleted\n"),
        "additions": None,
        "deletions": None,
        "binary": True,
        "mode": mode,
        "truncated": False,
        "change": ("added" if before is None else
                   "deleted" if after is None else "modified"),
        "before_sha256": _sha(before_bytes.hex()) if before is not None else None,
        "after_sha256": _sha(after_bytes.hex()) if after is not None else None,
        "patch_id": None,
    }


def side_by_side(before: Optional[str], after: Optional[str], path: str) -> Dict[str, Any]:
    before_text, before_truncated = _text(before)
    after_text, after_truncated = _text(after)
    left = before_text.splitlines()
    right = after_text.splitlines()
    matcher = difflib.SequenceMatcher(a=left, b=right, autojunk=False)
    rows: List[Dict[str, Any]] = []
    left_no = right_no = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                left_no += 1
                right_no += 1
                rows.append({"kind": "equal", "leftNo": left_no, "left": left[i1 + offset],
                             "rightNo": right_no, "right": right[j1 + offset]})
        elif tag == "delete":
            for offset in range(i1, i2):
                left_no += 1
                rows.append({"kind": "delete", "leftNo": left_no, "left": left[offset],
                             "rightNo": None, "right": None})
        elif tag == "insert":
            for offset in range(j1, j2):
                right_no += 1
                rows.append({"kind": "insert", "leftNo": None, "left": None,
                             "rightNo": right_no, "right": right[offset]})
        else:
            span = max(i2 - i1, j2 - j1)
            for offset in range(span):
                li = i1 + offset
                rj = j1 + offset
                left_line = left[li] if li < i2 else None
                right_line = right[rj] if rj < j2 else None
                if li < i2:
                    left_no += 1
                if rj < j2:
                    right_no += 1
                rows.append({"kind": "replace",
                             "leftNo": left_no if left_line is not None else None,
                             "left": left_line,
                             "rightNo": right_no if right_line is not None else None,
                             "right": right_line})
        if len(rows) >= MAX_ROWS:
            rows.append({"kind": "truncated", "leftNo": None, "left": "…",
                         "rightNo": None, "right": "…"})
            break
    return {"path": path, "rows": rows,
            "truncated": before_truncated or after_truncated or len(rows) >= MAX_ROWS}


def patch_id(unified: str) -> Optional[str]:
    """统一 diff 的稳定辅助标识；只用于辅助比较，不替代内容比较。"""
    if not unified.strip():
        return None
    kept = []
    for line in unified.splitlines():
        if line.startswith(("diff --git ", "--- ", "+++ ", "index ", "@@ ")):
            continue
        if line.startswith(("+", "-", " ")):
            kept.append(line)
    if not kept:
        return None
    return _sha("\n".join(kept))


def parse_unified(text: str, limit: int = 200_000) -> Dict[str, Any]:
    """切分记录里的统一 diff，保留原文；不尝试从它反推完整文件内容。"""
    raw = text[:limit]
    files: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    for line in raw.splitlines():
        if line.startswith("diff --git "):
            parts = line.split()
            path = parts[-1][2:] if len(parts) >= 4 else ""
            current = {"path": path, "lines": [line]}
            files.append(current)
        elif line.startswith(("--- ", "+++ ")):
            if current is None:
                current = {"path": "", "lines": []}
                files.append(current)
            current["lines"].append(line)
            if line.startswith("+++ ") and not current.get("path"):
                current["path"] = line[4:].strip().removeprefix("b/")
        else:
            if current is None:
                current = {"path": "", "lines": []}
                files.append(current)
            current["lines"].append(line)
    for item in files:
        item["unified"] = "\n".join(item.pop("lines"))
        item["patch_id"] = patch_id(item["unified"])
    return {"files": files, "truncated": len(text) > limit,
            "complete": not (len(text) > limit)}


def content_digest(files: List[Dict[str, Any]]) -> str:
    payload = sorted(
        (item.get("path", ""), item.get("before_sha256"), item.get("after_sha256"))
        for item in files)
    return hashlib.sha256(repr(payload).encode("utf-8")).hexdigest()


def diff_set(before_files: Dict[str, Optional[str]],
             after_files: Dict[str, Optional[str]],
             binary_files: Optional[Dict[str, Tuple[Optional[bytes], Optional[bytes]]]] = None
             ) -> Dict[str, Any]:
    """多文件 Diff。只处理调用方明确给出的完整内容。"""
    binary_files = binary_files or {}
    files: List[Dict[str, Any]] = []
    for path in sorted(set(before_files) | set(after_files) | set(binary_files)):
        if path in binary_files:
            before, after = binary_files[path]
            files.append(binary_diff(before, after, path))
        else:
            files.append(unified_diff(before_files.get(path), after_files.get(path), path))
    text = "\n".join(item["unified"] for item in files if item.get("unified"))
    return {
        "files": files,
        "unified": text,
        "additions": sum(item["additions"] or 0 for item in files),
        "deletions": sum(item["deletions"] or 0 for item in files),
        "contentDigest": content_digest(files),
        "patchId": patch_id(text),
        "binary": any(item.get("binary") for item in files),
        "truncated": any(item.get("truncated") for item in files),
    }
