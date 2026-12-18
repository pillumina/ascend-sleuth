"""metrics.trace —— trace 文件的读取与知识索引映射（读取层）。

所有脚本读 traces/*.yaml 都走这里；解析失败的 trace 按调用方需要记入错误或告警，
不静默丢单。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

import yaml

from exec_log_path import resolve_traces


def load_states(root: Path, traces_dir: Optional[Path] = None):
    """读 traces 状态列表。traces_dir 显式给了就用它，否则走共享侧语义（主工作目录）。"""
    base = Path(traces_dir) if traces_dir else resolve_traces(root)
    files = list(base.glob("*.yaml"))
    states = []
    for f in files:
        try:
            states.append(yaml.safe_load(f.read_text(encoding="utf-8")) or {})
        except Exception as e:  # noqa: BLE001
            print(f"WARN: 解析失败 {f}: {e}", file=sys.stderr)
    return states


def read_trace_file(path: Path):
    """解析单个 trace 文件；出错返回 (None, 错误说明)。"""
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}, None
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def ns_map_from_index(root: Path) -> dict:
    """case id → (namespace, category, score)。优先读生成索引；索引缺失则现扫 knowledge/。"""
    m = {}
    idx = root / "knowledge" / "_index.yaml"
    if idx.exists():
        doc = yaml.safe_load(idx.read_text(encoding="utf-8")) or {}
        for ns, cells in (doc.get("namespaces") or {}).items():
            for cat, cases in cells.items():
                for c in cases:
                    m[c.get("id")] = (ns, cat, (c.get("confidence") or {}).get("score"))
        return m
    kdir = root / "knowledge"
    try:
        import score_entries
        scores = score_entries.compute(root)["cases"]
    except Exception:
        scores = {}
    for f in kdir.rglob("*.yaml"):
        if f.name.startswith("_") or f.parent.name == "_archive":
            continue
        doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        ns = str(f.parent.relative_to(kdir))
        for c in doc.get("cases", []):
            cid = c.get("id")
            m[cid] = (ns, c.get("category"), (scores.get(cid) or {}).get("score"))
    return m
