# -*- coding: utf-8 -*-
"""种子候选：从文件、git 提交、已有候选或内联文本取一份可复现的起点。

种子候选与随机种子分开：这里只处理前者（内容与版本）；``seed`` 参数是算法用来
打乱顺序的整数，不影响起点。
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from .context import Workspace, WorkspaceError, sha256_text

REV_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,200}$")
TARGET_GLOBS = {
    "skill": ("skills/*/SKILL.md", "skills/**/*.md"),
    "knowledge": ("knowledge/**/*.yaml", "references/**/*.yaml"),
    "tooling": ("scripts/*.py", "scripts/**/*.py"),
    "harness": ("scripts/evolve/**/*.py", "scripts/*.py"),
}


def _git(ws: Workspace, args: List[str]) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(ws.root), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=20, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise WorkspaceError("E_GIT", f"git 调用失败：{exc}") from exc
    if proc.returncode != 0:
        raise WorkspaceError(
            "E_GIT",
            f"git {' '.join(args)} 失败：{(proc.stderr or proc.stdout).strip()[:400]}")
    return proc.stdout


def head_rev(ws: Workspace) -> str:
    try:
        return _git(ws, ["rev-parse", "HEAD"]).strip()
    except WorkspaceError:
        return ""


def list_target_files(ws: Workspace, target: str, limit: int = 200) -> List[Dict[str, Any]]:
    patterns = TARGET_GLOBS.get(target)
    if patterns is None:
        return []
    seen: Dict[str, Path] = {}
    for pattern in patterns:
        for path in ws.root.glob(pattern):
            if path.is_file() and ".git" not in path.parts:
                seen.setdefault(ws.rel(path), path)
    rows = []
    for rel, path in sorted(seen.items()):
        try:
            size = path.stat().st_size
        except OSError:
            continue
        rows.append({"path": rel, "bytes": size})
        if len(rows) >= limit:
            break
    return rows


def list_candidates(ws: Workspace, limit: int = 50) -> List[Dict[str, Any]]:
    """列出运行时目录里可当种子的历史候选。"""
    rows: List[Dict[str, Any]] = []
    names = ("selected.py", "candidate.patch", "result.json")
    for path in sorted(ws.base.glob("*/*")):
        if path.name not in names or not path.is_file():
            continue
        row = {
            "kind": "candidate",
            "path": ws.rel(path),
            "name": path.parent.name + "/" + path.name,
            "bytes": path.stat().st_size,
            "bytesLabel": f"{path.stat().st_size} 字节",
        }
        if path.name == "result.json":
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                row["summary"] = str(data.get("decision") or data.get("summary") or "")
            except (OSError, json.JSONDecodeError):
                row["summary"] = "结果文件读不出"
        rows.append(row)
        if len(rows) >= limit:
            break
    return rows


def _candidate_path(ws: Workspace, raw: str) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        if raw.startswith(".s2-replay"):
            path = ws.root / raw
        else:
            path = ws.base / raw
    path = path.resolve()
    try:
        path.relative_to(ws.base.resolve())
    except ValueError as exc:
        raise WorkspaceError("E_OUTSIDE_RUNTIME", f"候选路径 {raw!r} 不在运行时目录内") from exc
    if not path.is_file():
        raise WorkspaceError("E_NOT_FOUND", f"候选文件不存在：{raw}")
    return path


def inspect_seed(ws: Workspace, spec: Dict[str, Any]) -> Dict[str, Any]:
    kind = str(spec.get("kind") or "").strip()
    warnings: List[str] = []
    rev = ""
    path = ""
    if kind == "file":
        target = ws.inside_root(str(spec.get("path") or ""))
        if not target.is_file():
            raise WorkspaceError("E_NOT_FOUND", f"种子文件不存在：{spec.get('path')}")
        text = target.read_text(encoding="utf-8")
        path = ws.rel(target)
        rev = head_rev(ws)
    elif kind == "commit":
        raw_rev = str(spec.get("rev") or "").strip()
        if not REV_RE.match(raw_rev) or raw_rev.startswith("-"):
            raise WorkspaceError("E_ARGS", "git 提交号形状不对")
        rel = str(spec.get("path") or "").strip().replace("\\", "/")
        if not rel:
            raise WorkspaceError("E_ARGS", "从提交取种子需要 path")
        ws.inside_root(rel)
        text = _git(ws, ["show", f"{raw_rev}:{rel}"])
        path = rel
        rev = raw_rev
    elif kind == "candidate":
        target = _candidate_path(ws, str(spec.get("path") or ""))
        text = target.read_text(encoding="utf-8")
        path = ws.rel(target)
        rev = head_rev(ws)
        if target.suffix == ".json":
            warnings.append("选中的是 result.json；它不是候选文本，作为种子前要确认内容。")
    elif kind == "inline":
        text = str(spec.get("text") or "")
        path = ""
        rev = head_rev(ws)
    else:
        raise WorkspaceError("E_ARGS", "kind 必须是 file / commit / candidate / inline")

    if not text.strip():
        raise WorkspaceError("E_EMPTY_SEED", "种子内容为空")
    digest = sha256_text(text)
    lines = text.count("\n") + 1
    if len(text) > 200_000:
        warnings.append(f"种子有 {len(text)} 字符；多数算法会把它整段放进上下文。")
    return {
        "kind": kind,
        "path": path,
        "rev": rev,
        "digest": digest,
        "bytes": len(text.encode("utf-8")),
        "lines": lines,
        "preview": text if len(text) <= 8000 else text[:8000] + "\n…（预览已截断）",
        "truncated": len(text) > 8000,
        "warnings": warnings,
    }


def materialize_seed(ws: Workspace, spec: Dict[str, Any], directory: Path) -> Dict[str, Any]:
    """把种子写成执行包里的固定文件，并返回元数据（含摘要）。"""
    info = inspect_seed(ws, spec)
    spec_dir = directory / "seed"
    spec_dir.mkdir(parents=True, exist_ok=True)
    text = ""
    if info["kind"] == "file":
        text = ws.inside_root(info["path"]).read_text(encoding="utf-8")
    elif info["kind"] == "commit":
        text = _git(ws, ["show", f"{info['rev']}:{info['path']}"])
    elif info["kind"] == "candidate":
        text = _candidate_path(ws, info["path"]).read_text(encoding="utf-8")
    else:
        text = str(spec.get("text") or "")
    suffix = Path(info["path"]).suffix or ".txt"
    target = spec_dir / ("candidate" + suffix)
    target.write_text(text, encoding="utf-8")
    meta = dict(info, file=target.relative_to(directory).as_posix())
    (spec_dir / "seed.json").write_text(
        yaml.safe_dump(meta, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return meta
