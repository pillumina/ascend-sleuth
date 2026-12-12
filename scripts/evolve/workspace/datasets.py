# -*- coding: utf-8 -*-
"""Dataset Explorer：只读发现当前检出与运行时目录里的数据来源。

数据来源的路径、数量与格式从磁盘现算；用途、消费者与隔离要求来自本仓的
SampleStore / Evaluator / Pipeline 与少量人工标注。不把“仓库里有这个目录”当成
“当前算法能直接用”，也不把静态说明当成实时状态。
"""

from __future__ import annotations

import json
import os
import fnmatch
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, Optional

import yaml

from .context import Workspace, WorkspaceError

MAX_PREVIEW = 12000

SOURCES: List[Dict[str, Any]] = [
    {
        "id": "eval-core",
        "name": "eval/core/samples",
        "label": "核心样本（regression / test）",
        "path": "eval/core/samples",
        "kind": "sample-yaml",
        "purpose": "受保护的回归与测试样本；用于判定改动是否退化。",
        "origin": "维护者从已闭环 issue / postmortem / trace 沉淀，随仓库提交。",
        "consumers": ["SampleStore.read_all", "evolve sample list/check",
                      "experiment gate", "workspace dataset check"],
        "governance": "受保护：purpose 为 regression/test 的样本不得进入搜索角色。",
        "sensitive": False,
        "protected": True,
        "usableFor": ["eval", "dev", "train"],
    },
    {
        "id": "eval-s2",
        "name": "eval/s2",
        "label": "S2 校准与回放夹具",
        "path": "eval/s2",
        "kind": "fixture-yaml",
        "purpose": "S2 replay 校准与稳定性检查用的夹具，不是实验样本队列。",
        "origin": "从历史轨迹整理的校准数据，随仓库提交。",
        "consumers": ["scripts/s2_replay.py", "scripts/s2_calibration.py",
                      "evolve replay"],
        "governance": "只读夹具；不能直接当 SampleStore 样本绑定到实验角色。",
        "sensitive": True,
        "protected": False,
        "usableFor": [],
    },
    {
        "id": "eval-golden",
        "name": "eval/golden",
        "label": "Golden 回归样本",
        "path": "eval/golden",
        "kind": "fixture-yaml",
        "purpose": "golden-case 回归；断言 top-3 命中，不用于单次实验判定。",
        "origin": "公开构造示例 + 私有夹具（真实夹具不进公开仓）。",
        "consumers": ["eval/golden 回归套件", "scripts/replay_golden.py"],
        "governance": "回归门禁数据；不能随意改成实验样本。",
        "sensitive": False,
        "protected": True,
        "usableFor": [],
    },
    {
        "id": "eval-holdout",
        "name": "eval/holdout.yaml",
        "label": "封存对照集（holdout）",
        "path": "eval/holdout.yaml",
        "kind": "holdout",
        "purpose": "按内容哈希封存的留出对照；防止实验反复使用同一批题。",
        "origin": "维护者封存，变更需 reseal 与 holdout-change 标签。",
        "consumers": ["scripts/holdout.py", "evolve holdout_guard", "experiment gate"],
        "governance": "封存：内容被哈希钉住；不能当普通实验样本消费。",
        "sensitive": False,
        "protected": True,
        "usableFor": [],
    },
    {
        "id": "eval-ixn",
        "name": "eval/ixn-arena",
        "label": "ixn-arena 非 held_out 样本",
        "path": "eval/ixn-arena",
        "kind": "fixture-yaml",
        "purpose": "外部 ixn-arena 的 gold 样本导入源；held_out 不导入。",
        "origin": "由 ixn 导入流程写入。",
        "consumers": ["evolve sample import-ixn"],
        "governance": "只取非 held_out；导入后进入 SampleStore 才可被实验绑定。",
        "sensitive": False,
        "protected": False,
        "usableFor": ["eval", "dev", "train"],
    },
    {
        "id": "eval-ask",
        "name": "eval/ask",
        "label": "Ask 评测集与答案键",
        "path": "eval/ask",
        "kind": "qa-yaml",
        "purpose": "知识库快问快答的评测用例与答案键，不是 RSI 搜索样本。",
        "origin": "维护者整理，随仓库提交。",
        "consumers": ["eval_ask 评测脚本", "eval/ask/rubric.md"],
        "governance": "答案键与用例分离；不能直接绑定为诊断样本。",
        "sensitive": False,
        "protected": False,
        "usableFor": [],
    },
    {
        "id": "runtime-samples",
        "name": ".s2-replay/evolve/samples",
        "label": "运行时样本队列",
        "path": ".s2-replay/evolve/samples",
        "kind": "sample-yaml",
        "purpose": "候选/active 样本；演示样本与本地新样本放这里，不进 git。",
        "origin": "evolve sample new / import / 演示脚本创建。",
        "consumers": ["SampleStore", "experiment arms", "workspace materials"],
        "governance": "运行时数据；可以被实验绑定，但不会随 Git 同步。",
        "sensitive": False,
        "protected": False,
        "usableFor": ["train", "dev", "eval", "audit", "feedback"],
    },
    {
        "id": "traces",
        "name": "traces",
        "label": "诊断轨迹",
        "path": "traces",
        "kind": "trace-yaml",
        "purpose": "诊断过程与证据；可作为 issue/trace 样本的原始材料。",
        "origin": "diagnose / resume-diagnosis 运行时写入。",
        "consumers": ["trace 归因", "evolve sample new --from trace", "面板"],
        "governance": "含客户数据，私有面；预览只给元数据，不给正文。",
        "sensitive": True,
        "protected": False,
        "usableFor": [],
    },
    {
        "id": "knowledge",
        "name": "knowledge",
        "label": "知识库 case",
        "path": "knowledge",
        "kind": "case-yaml",
        "purpose": "已沉淀的诊断 case；可作为回归样本的来源，不是实验样本本身。",
        "origin": "to-postmortem / groom 合入，随仓库提交。",
        "consumers": ["diagnose Tier 2", "evolve sample new --from postmortem"],
        "governance": "私有面，含客户数据；只列计数，不预览正文。",
        "sensitive": True,
        "protected": False,
        "usableFor": [],
    },
]

ROLE_INFO: List[Dict[str, Any]] = [
    {"id": "train", "label": "Train", "isDataset": True,
     "what": "驱动反思或改写的样本。", "why": "给搜索提供可学习的失败与成功案例。",
     "produced": "实验前准备；运行中可追加。", "consumed": "propose / reflect / optimize 动作。",
     "readers": ["skillopt", "reapo"], "examples": ["VAL-RSI-01", "VAL-RSI-02"],
     "distinction": "不参与最终判定；与 eval 必须分开。"},
    {"id": "dev", "label": "Dev", "isDataset": True,
     "what": "每批改动后全量复评的开发集。", "why": "决定一批改动是否采纳。",
     "produced": "实验前准备。", "consumed": "每轮批次评估。",
     "readers": ["skillopt"], "examples": ["VAL-RSI-02"],
     "distinction": "与 train 分开；可被对照臂读取。"},
    {"id": "eval", "label": "Eval", "isDataset": True,
     "what": "每个候选都要评分的评估样本。", "why": "选择与判定的主读数。",
     "produced": "实验前准备。", "consumed": "evaluate 动作、gate。",
     "readers": ["gepa", "baseline", "reapo"], "examples": ["REG-COMMON-CPU-CACHE-MISS"],
     "distinction": "搜索结果可看；与 test 隔离。"},
    {"id": "test", "label": "Test", "isDataset": True,
     "what": "最终留出测试集。", "why": "防止搜索过拟合。",
     "produced": "封存后只读。", "consumed": "最终评估，不进搜索。",
     "readers": [], "examples": ["LOCAL-VLLM-PROJECT-VLLM-ASCEND-19498"],
     "distinction": "loops 禁止读 test 角色；与 eval 是治理差别，不是目录差别。"},
    {"id": "regression", "label": "Regression", "isDataset": True,
     "what": "已修复问题的回归样本。", "why": "防止改动让旧问题复发。",
     "produced": "修复后沉淀。", "consumed": "回归门禁、对照评估。",
     "readers": ["experiment gate"], "examples": ["REG-COMMON-CPU-THREAD-SWITCH"],
     "distinction": "purpose 是回归，不是数据角色；ReAPO 拒绝进入优化。"},
    {"id": "holdout", "label": "Holdout", "isDataset": False,
     "what": "按内容哈希封存的对照集。", "why": "防止反复使用同一批题调参。",
     "produced": "封存时。", "consumed": "holdout 校验，不进实验。",
     "readers": ["holdout_guard"], "examples": ["eval/holdout.yaml"],
     "distinction": "治理机制，不是目录或角色。"},
    {"id": "audit", "label": "Audit", "isDataset": True,
     "what": "留一效用审计的样本。", "why": "判断某个单元是否值得保留。",
     "produced": "审计前准备。", "consumed": "LOO audit。",
     "readers": ["loo"], "examples": ["REG-COMMON-*"],
     "distinction": "不产出新候选。"},
    {"id": "feedback", "label": "Feedback", "isDataset": False,
     "what": "逐样本失败原因与分数。", "why": "驱动下一轮改写。",
     "produced": "运行中。", "consumed": "propose / reflect。",
     "readers": ["gepa", "skillopt", "reapo"], "examples": ["逐样本 score/feedback"],
     "distinction": "运行产物，不是预先准备的数据集。"},
    {"id": "trace", "label": "Trace", "isDataset": False,
     "what": "一次诊断的事件流与证据。", "why": "提供真实问题与证据。",
     "produced": "诊断时。", "consumed": "样本准备、归因。",
     "readers": ["sample new --from trace"], "examples": ["traces/*.yaml"],
     "distinction": "原始材料，不是实验样本。"},
    {"id": "rollout", "label": "Rollout", "isDataset": False,
     "what": "候选在样本上的执行记录。", "why": "记录实际跑过什么。",
     "produced": "运行中。", "consumed": "judge / 成本核算。",
     "readers": ["experiment_session"], "examples": ["experiment rollouts"],
     "distinction": "执行记录，不是数据集。"},
]


def _linked(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _safe_files(path: Path) -> List[Path]:
    """Never traverse links, including directory junctions and cyclic links."""
    if _linked(path) or not path.exists():
        return []
    if path.is_file():
        return [path]
    rows = []
    for directory, dirs, files in os.walk(path, followlinks=False):
        base = Path(directory)
        dirs[:] = [name for name in dirs if not _linked(base / name)]
        rows.extend(base / name for name in files if not _linked(base / name))
    return sorted(rows)


def _count_files(path: Path, patterns=("*.yaml", "*.yml", "*.json", "*.md")) -> int:
    return sum(1 for item in _safe_files(path)
               if path.is_file() or any(fnmatch.fnmatch(item.name, pattern) for pattern in patterns))


def _valid_samples(path: Path, kind: str) -> int:
    if not path.exists():
        return 0
    files = [item for item in _safe_files(path) if path.is_file() or item.suffix == ".yaml"]
    valid = 0
    for file in files:
        try:
            data = yaml.safe_load(file.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError, UnicodeDecodeError):
            continue
        if kind == "sample-yaml":
            if isinstance(data, dict) and data.get("id") and data.get("input") is not None:
                valid += 1
        elif kind == "case-yaml":
            if isinstance(data, dict) and data.get("id"):
                valid += 1
        elif kind == "trace-yaml":
            if isinstance(data, dict) and data.get("session_id"):
                valid += 1
        else:
            if isinstance(data, (dict, list)):
                valid += 1
    return valid


def _used_ids(ws: Workspace) -> set:
    used = set()
    try:
        for event in ws.store().read(kind="experiment"):
            data = event.get("data") or {}
            experiment = data.get("experiment") or {}
            used.update(str(item) for item in experiment.get("samples") or [])
    except Exception:
        pass
    return used


def _compat(source: Dict[str, Any], descriptor: Optional[Any],
            used: set, samples: List[Any]) -> Dict[str, str]:
    role_names = {role for role, _ in _role_map(descriptor)} if descriptor else set()
    if not descriptor:
        return {"level": "unknown", "reason": "没有选算法"}
    if source["id"] == "eval-core":
        return {"level": "conditional",
                "reason": "样本受保护；只能选 purpose 非 test/regression 的样本进入搜索角色。"}
    if source["id"] == "runtime-samples":
        return {"level": "direct", "reason": "SampleStore 直接读取，可绑定角色。"}
    if source["id"] in ("eval-s2", "eval-golden", "eval-holdout", "eval-ask"):
        return {"level": "not-applicable", "reason": "治理用途不是实验样本；需要转换或另建样本。"}
    if source["id"] == "eval-ixn":
        return {"level": "convert",
                "reason": "先经 evolve sample import-ixn 导入 SampleStore，再绑定角色。"}
    if source["id"] == "traces":
        return {"level": "convert",
                "reason": "先经 sample new --from trace 转成样本；trace 本身不是样本。"}
    if source["id"] == "knowledge":
        return {"level": "convert",
                "reason": "先经 sample new --from postmortem 生成样本；case 不是实验样本。"}
    return {"level": "unknown", "reason": "未登记"}


def _role_map(descriptor: Any) -> List[tuple]:
    roles = []
    for material in descriptor.materials:
        if material.role in ("train", "dev", "eval", "audit", "feedback"):
            roles.append((material.id, material.state))
    return roles


def _sample_index(ws: Workspace) -> List[Dict[str, Any]]:
    rows = []
    try:
        for sample in ws.samples():
            rows.append({"id": sample.id, "purpose": sample.purpose,
                         "status": sample.status, "origin": sample.origin,
                         "objectType": sample.object_type})
    except Exception:
        pass
    return rows


def _source_root(ws: Workspace, source: Dict[str, Any]) -> Path:
    anchor = ws.base if source["id"] == "runtime-samples" else ws.root
    rel = "samples" if source["id"] == "runtime-samples" else source["path"]
    current = anchor
    for part in Path(rel).parts:
        current = current / part
        if _linked(current):
            raise WorkspaceError("E_SYMLINK", "数据来源不允许经过符号链接")
    return current


def _file_rows(ws: Workspace, path: Path, limit: int = 200) -> List[Dict[str, Any]]:
    rows = _safe_files(path)[:limit]
    base = path if path.is_dir() else path.parent
    return [{"path": item.relative_to(base).as_posix(), "bytes": item.stat().st_size,
             "name": item.name} for item in rows]


def _preview(ws: Workspace, source: Dict[str, Any]) -> Dict[str, Any]:
    path = _source_root(ws, source)
    if not path.exists():
        return {"available": False, "reason": "路径不存在"}
    if source["sensitive"]:
        return {"available": False, "reason": "该来源含客户数据，页面只展示元数据，不预览正文。",
                "restricted": True, "files": _file_rows(ws, path, 50)}
    safe_files = _safe_files(path)
    files = [item for item in safe_files if path.is_file() or item.suffix == ".yaml"][:1]
    if not files:
        files = safe_files[:1]
    if not files:
        return {"available": False, "reason": "没有可预览的文件"}
    file = files[0]
    text = file.read_text(encoding="utf-8", errors="replace")
    raw = text[:MAX_PREVIEW]
    structured = None
    try:
        data = yaml.safe_load(text)
        if isinstance(data, dict):
            structured = {key: _shape(value) for key, value in data.items()}
        elif isinstance(data, list):
            structured = {"listLength": len(data), "first": _shape(data[0]) if data else None}
    except yaml.YAMLError:
        structured = None
    return {"available": True, "path": ws.rel(file), "bytes": len(text.encode("utf-8")),
            "raw": raw, "truncated": len(text) > MAX_PREVIEW,
            "structured": structured, "protected": bool(source.get("protected")),
            "files": _file_rows(ws, path),
            "exposure": _exposure(source)}


def read_dataset_file(ws: Workspace, source_id: str, rel: str) -> Dict[str, Any]:
    source = next((item for item in SOURCES if item["id"] == source_id), None)
    if source is None:
        raise WorkspaceError("E_NOT_FOUND", f"未知数据来源 {source_id!r}")
    if source["sensitive"]:
        raise WorkspaceError("E_RESTRICTED", "该来源含客户数据，正文不通过通用文件接口读取")
    root = _source_root(ws, source)
    if not root.exists() or not root.is_dir():
        raise WorkspaceError("E_NOT_FOUND", "来源目录不存在")
    if (not isinstance(rel, str) or not rel or Path(rel).is_absolute()
            or PureWindowsPath(rel).drive or "\\" in rel
            or any(part in ("", ".", "..") for part in rel.split("/"))):
        raise WorkspaceError("E_OUTSIDE_SOURCE", "文件路径必须是来源目录内的相对路径")
    if _linked(root):
        raise WorkspaceError("E_SYMLINK", "不读取符号链接")
    raw_target = root / rel
    current = root
    for part in Path(rel).parts:
        current = current / part
        if _linked(current):
            raise WorkspaceError("E_SYMLINK", "不读取符号链接")
    target = raw_target.resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError as exc:
        raise WorkspaceError("E_OUTSIDE_SOURCE", "文件不在该来源目录内") from exc
    if not target.is_file():
        raise WorkspaceError("E_NOT_FOUND", "文件不存在")
    if target.stat().st_size > MAX_PREVIEW:
        raise WorkspaceError("E_TOO_LARGE", f"文件超过 {MAX_PREVIEW} 字节")
    text = target.read_text(encoding="utf-8", errors="replace")
    return {"source": source_id, "path": ws.rel(target), "bytes": len(text.encode("utf-8")),
            "raw": text, "truncated": False, "exposure": _exposure(source)}


def _shape(value: Any, depth: int = 0) -> Any:
    if depth >= 2:
        return type(value).__name__
    if isinstance(value, dict):
        return {key: _shape(item, depth + 1) for key, item in list(value.items())[:12]}
    if isinstance(value, list):
        return [ _shape(item, depth + 1) for item in value[:2] ]
    if isinstance(value, str):
        return value[:120]
    return value


def _exposure(source: Dict[str, Any]) -> Dict[str, Any]:
    if source["id"] in ("eval-core", "eval-holdout", "eval-golden"):
        return {"agent": "只给 input/现象；expected 不交给搜索过程。",
                "evaluator": "evaluator 读 expected/rubric 判分。",
                "protected": "purpose=test/regression 或 holdout 的样本不得进入搜索角色。"}
    if source["id"] in ("runtime-samples", "eval-ixn"):
        return {"agent": "按角色绑定；train/eval 输入可给执行者。",
                "evaluator": "expected 只给判分者。",
                "protected": "同一实验里 train/eval 不得重叠。"}
    return {"agent": "不直接给 agent。", "evaluator": "不直接消费。",
            "protected": "先转换与人工确认。"}


def inspect_datasets(ws: Workspace, algorithm_id: str = "") -> Dict[str, Any]:
    descriptor = ws.algorithm(algorithm_id) if algorithm_id else None
    used = _used_ids(ws)
    samples = _sample_index(ws)
    sources = []
    for source in SOURCES:
        path = (ws.base / "samples" if source["id"] == "runtime-samples"
                else ws.root / source["path"])
        exists = path.exists()
        file_count = _count_files(path)
        valid = _valid_samples(path, source["kind"]) if exists else 0
        sources.append({
            **{key: source[key] for key in
               ("id", "name", "label", "path", "kind", "purpose", "origin",
                "consumers", "governance", "sensitive", "protected", "usableFor")},
            "absolute": str(path),
            "exists": exists,
            "fileCount": file_count,
            "validCount": valid,
            "format": _format_of(source["kind"]),
            "structure": _structure_of(source["kind"]),
            "usedInRsi": bool(used & {row["id"] for row in samples})
            if source["id"] in ("eval-core", "runtime-samples") else False,
            "usedSamples": len(used & {row["id"] for row in samples})
            if source["id"] in ("eval-core", "runtime-samples") else 0,
            "compatibility": _compat(source, descriptor, used, samples),
            "limits": source["governance"],
        })
    roles = []
    role_map = dict(_role_map(descriptor)) if descriptor else {}
    for role in ROLE_INFO:
        rows = [row for row in samples if row["purpose"] == role["id"]]
        roles.append({**role, "available": len(rows),
                      "requiredByAlgorithm": role["id"] in role_map,
                      "algorithmState": role_map.get(role["id"], "")})
    return {
        "schema": "rsi-datasets-v1",
        "root": str(ws.root),
        "base": str(ws.base),
        "sources": sources,
        "roles": roles,
        "algorithm": descriptor.id if descriptor else "",
        "roleMap": role_map,
        "sampleCount": len(samples),
        "usedSampleIds": sorted(used),
        "notes": ["存在不等于可用：治理用途、隔离要求与算法角色共同决定兼容性。",
                  "运行时样本与 traces 不随 Git 同步；换机器要重新生成或导入。",
                  "敏感来源只给元数据；页面可看不等于 Agent 执行时可读。"],
    }


def preview_dataset(ws: Workspace, source_id: str) -> Dict[str, Any]:
    source = next((item for item in SOURCES if item["id"] == source_id), None)
    if source is None:
        raise WorkspaceError("E_NOT_FOUND", f"未知数据来源 {source_id!r}")
    return {"source": source["id"], **_preview(ws, source)}


def algorithm_data_flow(ws: Workspace, algorithm_id: str) -> Dict[str, Any]:
    descriptor = ws.algorithm(algorithm_id)
    roles = _role_map(descriptor)
    nodes = [
        {"id": "existing", "label": "已有数据来源",
         "detail": "eval/core 样本、运行时样本、trace / case"},
        {"id": "prepare", "label": "样本准备与检查",
         "detail": "SampleStore + dataset checks"},
        {"id": "bind", "label": "角色绑定",
         "detail": "、".join(f"{role}（{state}）" for role, state in roles) or "无预置角色"},
        {"id": "search", "label": "搜索 / 提案",
         "detail": descriptor.id + ("（ProposalLoop）" if descriptor.family == "policy" else "（LoopSpec 驱动）")},
        {"id": "evaluate", "label": "评测",
         "detail": "评测面与逐样本分数"},
        {"id": "record", "label": "RSIStore",
         "detail": "实验、判定、rollout 与成本"},
    ]
    edges = [["existing", "prepare"], ["prepare", "bind"], ["bind", "search"],
             ["search", "evaluate"], ["evaluate", "record"]]
    if any(state not in ("unsupported",) for _, state in roles):
        edges.append(["evaluate", "search"])
    generated = [role for role, state in roles if state in ("generated", "optional")]
    return {
        "schema": "rsi-dataflow-v1",
        "algorithm": descriptor.id,
        "family": descriptor.family,
        "nodes": nodes,
        "edges": edges,
        "beforeRun": [role for role, _ in roles],
        "duringRun": ["feedback", "rollout", "candidate scores"] if generated else ["rollout"],
        "afterRun": ["experiment record", "comparison"],
        "notes": ["箭头只表示本算法实际声明的角色与动作，不套用统一流程图。",
                  "独立的 test / holdout 不进入搜索箭头。",
                  "运行中产生的反馈只有 loop 声明了 worker/optimize 动作才回到下一轮。"],
    }


def _format_of(kind: str) -> str:
    return {"sample-yaml": "YAML（一条样本一个文件）",
            "case-yaml": "YAML（case 词条）",
            "trace-yaml": "YAML（trace 事件流）",
            "fixture-yaml": "YAML / JSON 夹具",
            "holdout": "YAML（哈希封存清单）",
            "qa-yaml": "YAML（用例 + 答案键）"}.get(kind, "未知")


def _structure_of(kind: str) -> str:
    return {"sample-yaml": "id / status / object_type / purpose / input / expected / provenance",
            "case-yaml": "id / title / symptoms / diagnosis / severity",
            "trace-yaml": "session_id / trace[] / summary / status",
            "fixture-yaml": "按评测集定义",
            "holdout": "items[] + content hash",
            "qa-yaml": "cases[] / answer keys"}.get(kind, "未登记")
