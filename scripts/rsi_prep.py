#!/usr/bin/env python3
"""rsi_prep.py —— DSH 实验台的本地准备桥。

读仓库里的配置、种子与样本，按原生契约校验，写出一份执行包。
写三类配置：``sleuth.config.yaml``、既有 ``config/rsi/recipes/*.yaml``、运行时执行包；
探索、验证、归因与提案任务分别写在 ``.s2-replay/evolve/workspace/{prep,validation,attributions,proposals}``。
备份与锁也落在运行时 ``.s2-replay/evolve/workspace``。只在导入 Agent 写回的提案时
向 RSIStore 追加一条 ``proposal`` 事件；不调用模型，不直接改仓库文件。

动作（host 经 ``rsi-prep`` RPC 调用）：
  bootstrap                       算法/目标/区域/recipe/样本/配置索引与默认值
  read        {kind,id,path}      配置文件、种子文件、样本预览（当前内容摘要与保护答案分开）
  validate    {kind,id,text}      配置校验（不落盘）
  save        {kind,id,text,...}  校验后原子写，带 sha 冲突检测与备份
  config-backups {kind,id}         列出配置保存时留下的可恢复备份
  config-restore {kind,id,name,...} 校验并恢复一份备份，恢复前再备份当前配置
  config-defaults                 全局与 recipe 默认值（界面标「默认」）
  seed-files  {target,component}  可作为种子的文件
  seed-slice  {path,start,end}    按行截取种子
  effective   {draft}             分层生效值与来源
  materials   {draft}             材料准备状态
  protocol    {draft}             实验约束
  generate    {draft}             生成 ExperimentSpec、任务卡与命令
  preps                           列出本地执行包（含策略包与损坏包）
  prep-load   {id}                读取执行包并还原成草稿
  runs                            扫描执行包的运行登记，列出进行中的搜索
  run-monitor {prepId,runId,cursor} 读取一次运行的候选树、预算与增量事件
  traces / attribute / attributions / attribution-task / attribution-import  归因目录、任务与导入
  proposal-task / proposal-tasks / proposal-import                 提案生成任务、列表与导入
  proposal-compare               比较同一提案的两个记录版本
  validation-package / validation-packages / validation-package-load
                                 从已有 Proposal 生成、列出与恢复验证执行包
  candidate-read {experimentId,candidateId,...} 从搜索 state 读候选正文与目标文件信息
  validation-save / validation-task / validation-read / validation-finalize
                                 旧候选交接动作；新页面使用 validation-package 系列
  judge-preview {eventId}         按事件记录的路径、目录范围与摘要预览判定文件

退出码：0 成功（业务错误也在 JSON 里，``ok=false``）；2 参数或未预期错误。
"""

from __future__ import annotations

import argparse
import copy
import difflib
import hashlib
import json
import re
import shlex
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli import main_entry  # noqa: E402
from _fs import atomic_write_text  # noqa: E402
from exec_log_path import log_lock  # noqa: E402
from evolve.cli.common import guard_isolated_samples  # noqa: E402
from evolve.contracts import DECISIONS as VALIDATION_DECISIONS  # noqa: E402
from evolve.evaluations.registry import get_eval_profile  # noqa: E402
from evolve.experiment_spec import ExperimentSpec  # noqa: E402
from evolve.experiment_session import (EXPERIMENT_STATE_SCHEMA, ExperimentError,  # noqa: E402
                                       ExperimentSession)
from evolve.loops import (BUDGET_KINDS, SAMPLE_ROLES, content_digest, get_loop,  # noqa: E402
                          loop_ids, param_errors)
from evolve.policy import DEFAULTS as POLICY_DEFAULTS  # noqa: E402
from evolve.policy import load_config_policy, validate_policy  # noqa: E402
from evolve.proposal_engine import proposal_from_draft  # noqa: E402
from evolve.proposals import request as proposal_request  # noqa: E402
from evolve.proposals import validate_draft  # noqa: E402
from evolve.recipes import load_recipes  # noqa: E402
from evolve.regions import REGIONS, region_files, resolve_region, resolve_scope  # noqa: E402
from evolve.samples import SampleStore, StoreError, sample_digest  # noqa: E402
from evolve.targets.registry import TARGETS, get_target  # noqa: E402

import sleuth_config as SC  # noqa: E402
from evolve import workbench_attribution  # noqa: E402
from evolve.trace_source import TraceSourceError  # noqa: E402

PREP_SCHEMA = "rsi-prep-v1"
VALIDATION_SCHEMA = "rsi-validation-v1"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
AGENT_SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
TEXT_LIMIT = 4000
SEED_LIMIT = 300_000
SEED_FILES_LIMIT = 100
SEED_FILES_BYTES_LIMIT = 512 * 1024
CONFIG_KINDS = ("global", "recipe")
# 非原生提案策略：只生成独立命令与任务卡，不生成 ExperimentSpec。
PROPOSAL_POLICIES = {
    "alphaevolve": {
        "label": "AlphaEvolve 提案选择",
        "description": "按正确性与目标分箱保留精英提案；用 experiment search 读场景文件。",
    },
}


class PrepError(Exception):
    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


# ---------------------------------------------------------------- 基础工具

def sha256_text(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _draft_request_digest(draft: Dict[str, Any]) -> str:
    """同一份生成请求的可比摘要；键顺序不影响结果。"""
    try:
        return sha256_text(json.dumps(draft, sort_keys=True, ensure_ascii=False,
                                      separators=(",", ":"), allow_nan=False))
    except (TypeError, ValueError):
        return ""


def clip(value: Any, limit: int = TEXT_LIMIT) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[:limit] + "…（已截断）"


def rel_path(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return str(path)


def inside(root: Path, raw: str) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        path = root / path
    path = path.resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise PrepError("E_OUTSIDE_ROOT", f"{raw!r} 不在检出 {root} 内") from exc
    return path


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PrepError("E_READ", f"读不出 {path}: {exc}") from exc


def global_path(root: Path) -> Path:
    return root / "sleuth.config.yaml"


def recipe_dir(root: Path) -> Path:
    return root / "config" / "rsi" / "recipes"


def recipe_path(root: Path, recipe_id: str) -> Path:
    if not NAME_RE.match(recipe_id):
        raise PrepError("E_ARGS", "recipe id 只接受字母、数字与 . _ -")
    path = recipe_dir(root) / (recipe_id + ".yaml")
    if not path.is_file():
        raise PrepError("E_NOT_FOUND", f"没有 recipe {recipe_id!r}")
    return path


def config_root(root: Path, args: argparse.Namespace) -> Path:
    """准备页与生成命令绑定同一个检出：默认用该检出自己的运行时目录。

    这样样本、状态、搜索结果与 `experiment arms --root <检出>` 完全一致；
    主检出与 worktree 各自独立，不和面板的展示来源错位。
    """
    explicit = getattr(args, "base", None)
    if explicit:
        return Path(explicit).resolve()
    return root / ".s2-replay" / "evolve"


def _dump_yaml(data: Any) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True,
                          default_flow_style=False)


def _json_file(path: Optional[str]) -> Dict[str, Any]:
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PrepError("E_ARGS", f"payload 读不出：{exc}") from exc
    if not isinstance(data, dict):
        raise PrepError("E_ARGS", "payload 必须是 JSON 对象")
    return data


def _git_head(root: Path) -> str:
    from evolve.cli.common import git_revision
    return git_revision(root)


# ---------------------------------------------------------------- bootstrap

def _loop_row(loop_id: str) -> Dict[str, Any]:
    spec = get_loop(loop_id)
    return {
        "id": spec.id,
        "version": spec.version,
        "kind": spec.kind,
        "targets": list(spec.targets),
        "roles": list(spec.required_roles),
        "fixedRoles": list(spec.fixed_roles),
        "params": dict(spec.params),
        "paramHelp": spec.param_help,
        "actions": [action.to_dict() for action in spec.actions],
        "description": spec.description,
        "supportsFiles": spec.supports_files,
    }


def _target_row(target_id: str) -> Dict[str, Any]:
    spec = TARGETS[target_id]
    try:
        profile = get_eval_profile(spec.eval_profile_id)
        eval_ready = bool(profile.implemented)
        eval_label = profile.label
    except Exception:
        eval_ready = False
        eval_label = spec.eval_profile_id
    return {
        "id": spec.id,
        "description": spec.description,
        "changeSurface": spec.change_surface,
        "evalProfile": spec.eval_profile_id,
        "evalLabel": eval_label,
        "evalReady": eval_ready,
        "authority": spec.authority,
        "allowedPaths": list(spec.allowed_paths),
        "forbiddenPaths": list(spec.forbidden_paths),
        "requiredChecks": list(spec.required_checks),
        "defaultAlgorithm": spec.default_algorithm,
    }


def _sample_row(root: Path, store: SampleStore, sample: Any) -> Dict[str, Any]:
    local = store.path_for(sample.id)
    core = store.core_path_for(sample.id)
    source = "runtime" if local.is_file() else ("core" if core.is_file() else "unknown")
    path = local if source == "runtime" else core
    title = str((sample.input or {}).get("title")
                or (sample.input or {}).get("phenomenon") or "")
    return {
        "id": sample.id,
        "status": sample.status,
        "purpose": sample.purpose,
        "objectType": sample.object_type,
        "sourceKind": source,
        "path": rel_path(root, path) if path.is_file() else "",
        "title": clip(title, 160),
    }


def _default_global_config() -> Dict[str, Any]:
    """内置默认值：配置表单里标「默认」用，不写回文件。"""
    defaults = copy.deepcopy(SC.DEFAULTS)
    defaults.setdefault("evolution", {})["policy"] = copy.deepcopy(POLICY_DEFAULTS)
    return defaults


def action_bootstrap(root: Path, base: Path) -> Dict[str, Any]:
    warnings: List[str] = []
    config: Dict[str, Any] = {}
    try:
        config = SC.load_config(root)
    except Exception as exc:
        warnings.append(f"配置读不出：{exc}")
    policy: Dict[str, Any] = {}
    try:
        policy = load_config_policy(config) if config else {}
    except Exception as exc:
        warnings.append(f"策略解析失败：{exc}")

    loops = []
    for loop_id in loop_ids():
        try:
            loops.append(_loop_row(loop_id))
        except Exception as exc:
            warnings.append(f"loop {loop_id}: {exc}")
    recipes = []
    try:
        recipes = [recipe.to_dict() for recipe in load_recipes(root).values()]
    except Exception as exc:
        warnings.append(f"recipe 读不出：{exc}")
    targets = [_target_row(target_id) for target_id in sorted(TARGETS)]
    regions = [
        {"id": region.id, "skill": region.skill, "targetKind": region.target_kind,
         "components": list(region.components), "paths": list(region.paths),
         "markers": list(region.markers), "description": region.description}
        for region in REGIONS.values()
    ]
    samples: List[Dict[str, Any]] = []
    try:
        store = SampleStore(base=base)
        for sample in store.read_all():
            samples.append(_sample_row(root, store, sample))
    except (StoreError, OSError) as exc:
        warnings.append(f"样本库读不出：{exc}")

    cpath = global_path(root)
    return {
        "ok": True,
        "schema": PREP_SCHEMA,
        "root": str(root),
        "base": str(base),
        "head": _git_head(root),
        "loops": loops,
        "recipes": recipes,
        # 提案搜索策略不是 LoopSpec，不能写进 arms arm；这里只给入口与命令。
        "proposalPolicies": [
            {
                "id": policy_id,
                "label": item["label"],
                "description": item["description"],
                "command": "python scripts/evolve.py experiment search "
                           "--root <检出> --scenario <scenario.json> --policy " + policy_id,
            }
            for policy_id, item in PROPOSAL_POLICIES.items()
        ],
        "targets": targets,
        "regions": regions,
        "defaults": {
            "target": (policy.get("experiment") or {}).get("target") or "skill",
            "loop": (policy.get("experiment") or {}).get("loop") or "",
            "recipe": (policy.get("experiment") or {}).get("recipe") or "",
        },
        "config": {"path": rel_path(root, cpath)},
        "configDefaults": {
            "global": _default_global_config(),
            "recipes": {
                recipe["id"]: {
                    "params": dict(next((loop["params"] for loop in loops
                                          if loop["id"] == recipe.get("loop")), {})),
                }
                for recipe in recipes
            },
        },
        "policy": _policy_summary(policy),
        "sampleSources": _sample_sources(root, base),
        "samples": samples,
        "warnings": warnings,
    }


def _policy_summary(policy: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "experiment": policy.get("experiment") or {},
        "objective": policy.get("objective") or {},
        "decision": policy.get("decision") or {},
        "samples": policy.get("samples") or {},
        "cost": policy.get("cost") or {},
        "autonomy": policy.get("autonomy") or {},
        "rubrics": policy.get("rubrics") or {},
    }


def _sample_sources(root: Path, base: Path) -> List[Dict[str, Any]]:
    store = SampleStore(base=base)
    runtime = store.samples_dir
    core = store.core_dir
    return [
        {"id": "runtime", "label": "运行时样本库", "path": rel_path(root, runtime),
         "exists": runtime.is_dir(),
         "count": len(list(runtime.glob("*.yaml"))) if runtime.is_dir() else 0},
        {"id": "core", "label": "仓库 core 样本", "path": rel_path(root, core),
         "exists": core.is_dir(),
         "count": len(list(core.glob("*.yaml"))) if core.is_dir() else 0},
    ]


# ---------------------------------------------------------------- 读文件

def config_document(text):
    try:
        value = yaml.safe_load(text) or {}
        return value if isinstance(value, dict) else None
    except yaml.YAMLError:
        return None


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def config_text(payload):
    if "document" in payload:
        if not isinstance(payload["document"], dict):
            raise PrepError("E_ARGS", "配置表单必须是对象")
        return _dump_yaml(payload["document"])
    return str(payload.get("text") or "")


def action_config_render(root, base, payload):
    text = config_text(payload)
    document = config_document(text)
    if document is None:
        raise PrepError("E_CONFIG", "YAML 不是有效的配置对象，请在原文中修正")
    return {"ok": True, "text": text, "document": document}


def action_read(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    kind = str(payload.get("kind") or "")
    if kind == "global":
        path = global_path(root)
        text = read_text(path) if path.is_file() else ""
        return {"ok": True, "kind": kind, "path": rel_path(root, path),
                "exists": path.is_file(), "text": text, "document": config_document(text), "sha256": sha256_text(text)}
    if kind == "recipe":
        path = recipe_path(root, str(payload.get("id") or ""))
        text = read_text(path)
        return {"ok": True, "kind": kind, "id": payload.get("id"),
                "path": rel_path(root, path), "exists": True,
                "text": text, "document": config_document(text), "sha256": sha256_text(text)}
    if kind == "pipelines":
        path = root / "config" / "rsi" / "pipelines.yaml"
        text = read_text(path) if path.is_file() else ""
        return {"ok": True, "kind": kind, "path": rel_path(root, path),
                "exists": path.is_file(), "text": text, "sha256": sha256_text(text)}
    if kind == "seed":
        path = inside(root, str(payload.get("path") or ""))
        if not path.is_file():
            raise PrepError("E_NOT_FOUND", f"没有这个文件：{payload.get('path')}")
        relative = rel_path(root, path)
        if any(part.startswith(".") for part in Path(relative).parts):
            raise PrepError("E_SEED_SCOPE", "种子预览不接受隐藏目录或 .git/.s2-replay 内的文件")
        target = str(payload.get("target") or "")
        component = str(payload.get("component") or "")
        allowed, why = _seed_allowed(root, target, component, path)
        if not allowed:
            raise PrepError("E_SEED_SCOPE", why)
        raw = path.read_bytes()
        if len(raw) > SEED_LIMIT:
            raise PrepError("E_TOO_LARGE",
                            f"种子文件超过 {SEED_LIMIT} 字节；先截取需要的行区间")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PrepError("E_READ", f"种子文件不是 UTF-8：{exc}") from exc
        lines = text.splitlines()
        return {"ok": True, "kind": kind, "path": relative,
                "text": text, "lines": len(lines), "bytes": len(raw),
                "sha256": sha256_text(text), "allowed": True, "why": ""}
    if kind == "sample":
        store = SampleStore(base=base)
        try:
            sample = store.require(str(payload.get("id") or ""))
        except StoreError as exc:
            raise PrepError("E_NOT_FOUND", str(exc)) from exc
        data = sample.to_dict()
        expected = data.get("expected") or {}
        visible = sample.purpose not in ("test", "holdout")
        local_path = store.path_for(sample.id)
        core_path = store.core_path_for(sample.id)
        source_path = (local_path if local_path.is_file()
                       else core_path if core_path.is_file() else None)
        content_digest = sample_digest(sample) if visible else None
        return {"ok": True, "kind": kind, "sample": {
            "id": sample.id, "status": sample.status, "purpose": sample.purpose,
            "objectType": sample.object_type, "origin": sample.origin,
            "source": sample.source,
            "input": {key: clip(value, TEXT_LIMIT)
                      for key, value in (sample.input or {}).items()},
            "expectedKeys": sorted(expected) if visible and isinstance(expected, dict) else [],
            "hasGroundTruth": bool(str(expected.get("resolution") or "").strip()) if visible else None,
            "rubric": (sample.rubric or {}) if visible else None,
            "rubricKeys": sorted(sample.rubric or {}) if visible and isinstance(sample.rubric, dict) else [],
            "nonDiagnostic": bool(sample.non_diagnostic),
            "path": _sample_row(root, store, sample).get("path", ""),
            "version": "未记录",
            "contentDigest": content_digest,
            "currentDigest": content_digest,
            "sampleDigest": content_digest,
            "digestKind": "sample-content-v1",
            "fileSha256": (hashlib.sha256(source_path.read_bytes()).hexdigest()
                           if visible and source_path is not None else None),
            "fileDigestKind": "file-bytes",
            "digestAccess": "可查看" if visible else "受保护，不提供当前摘要",
            "expected": {key: clip(value, TEXT_LIMIT) if isinstance(value, str) else value
                         for key, value in expected.items()}
            if visible else None,
            "answerAccess": "受保护，搜索不可见" if not visible else "可查看",
        }}
    raise PrepError("E_ARGS", f"未知的读取类型 {kind!r}")


def _seed_allowed(root: Path, target_id: str, component: str,
                   path: Path) -> Tuple[bool, str]:
    region = resolve_region(component)
    if not target_id:
        return False, "先选 target"
    if not region:
        return False, "先选区域；没有区域无法判断改动面"
    if region.target_kind != target_id:
        return False, f"区域属于 {region.target_kind}，不是 {target_id}"
    try:
        spec = get_target(target_id)
    except ValueError as exc:
        return False, str(exc)
    relative = rel_path(root, path)
    if target_id == "knowledge":
        want = "references/" if "reference" in region.id else "knowledge/"
        if not relative.startswith(want):
            return False, f"知识区域 {region.id} 只接受 {want} 下的文件"
    if spec.artifact.allowed(relative, region):
        return True, ""
    return False, f"路径不在 {target_id} 的允许改动面内"


def action_seed_files(root: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    target_id = str(payload.get("target") or "")
    component = str(payload.get("component") or "")
    region = resolve_region(component)
    rows: List[Dict[str, Any]] = []
    seen: set = set()
    candidates: List[Path] = []
    if region is not None:
        if region.paths:
            for raw in region.paths:
                path = root / raw
                if path.is_file():
                    candidates.append(path)
                elif path.is_dir():
                    candidates.extend(sorted(path.rglob("*"))[:200])
        elif region.target_kind == "knowledge":
            # 知识区改的是 case/reference 文件，不是 skill 正文。
            base_dir = root / ("references" if "reference" in region.id else "knowledge")
            candidates.extend(sorted(base_dir.rglob("*.yaml"))[:200])
        else:
            candidates.append(root / "skills" / region.skill / "SKILL.md")
    if not candidates and target_id in TARGETS:
        spec = TARGETS[target_id]
        for raw in spec.allowed_paths:
            path = root / raw.rstrip("/")
            if path.is_file():
                candidates.append(path)
            elif path.is_dir():
                candidates.extend(sorted(path.rglob("*"))[:200])
    for path in candidates:
        if not path.is_file() or path.name.startswith("."):
            continue
        relative = rel_path(root, path)
        if relative in seen:
            continue
        seen.add(relative)
        allowed, why = _seed_allowed(root, target_id, component, path)
        try:
            size = path.stat().st_size
        except OSError:
            continue
        rows.append({"path": relative, "bytes": size, "allowed": allowed, "why": why})
        if len(rows) >= 200:
            break
    return {"ok": True, "files": rows, "region": component, "target": target_id}


def action_seed_slice(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    path = inside(root, str(payload.get("path") or ""))
    if not path.is_file():
        raise PrepError("E_NOT_FOUND", f"没有这个文件：{payload.get('path')}")
    relative = rel_path(root, path)
    if any(part.startswith(".") for part in Path(relative).parts):
        raise PrepError("E_SEED_SCOPE", "种子截取不接受隐藏目录或 .git/.s2-replay 内的文件")
    allowed, why = _seed_allowed(root, str(payload.get("target") or ""),
                                  str(payload.get("component") or ""), path)
    if not allowed:
        raise PrepError("E_SEED_SCOPE", why)
    if path.stat().st_size > SEED_LIMIT:
        raise PrepError("E_TOO_LARGE", f"种子文件超过 {SEED_LIMIT} 字节")
    text = read_text(path)
    lines = text.splitlines()
    start = _line_number(payload.get("start"), 1, "起始行")
    end = _line_number(payload.get("end"), len(lines), "结束行")
    if start > end:
        raise PrepError("E_ARGS", "起始行不能大于结束行")
    if end > len(lines):
        raise PrepError("E_ARGS", f"结束行超过文件行数（{len(lines)}）")
    chosen = "\n".join(lines[start - 1:end])
    if text.endswith("\n") and end == len(lines):
        chosen += "\n"
    return {"ok": True, "text": chosen, "start": start, "end": end,
            "lines": len(lines), "sha256": sha256_text(chosen),
            "bytes": len(chosen.encode("utf-8"))}


def _line_number(value: Any, default: int, label: str) -> int:
    if value is None or value == "" or value == 0:
        return default
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise PrepError("E_ARGS", f"{label}必须是正整数") from exc
    if number < 1:
        raise PrepError("E_ARGS", f"{label}必须是正整数")
    return number


# ---------------------------------------------------------------- 配置校验与保存

def _validate_global(root: Path, text: str) -> Dict[str, Any]:
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return {"ok": False, "errors": [f"YAML 语法错误：{exc}"], "warnings": []}
    if not isinstance(raw, dict):
        return {"ok": False, "errors": ["配置根节点必须是映射"], "warnings": []}
    warnings: List[str] = []
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", prefix="sleuth-config-",
                                     delete=False, encoding="utf-8") as handle:
        handle.write(text)
        temp_path = Path(handle.name)
    try:
        try:
            config = SC.load_config(root, temp_path)
            policy = load_config_policy(config)
        except Exception as exc:
            return {"ok": False, "errors": [str(exc)], "warnings": warnings}
        if not (config.get("deployment") or {}).get("name"):
            warnings.append("deployment.name 为空；记录来源会用检出目录名。")
        return {"ok": True, "errors": [], "warnings": warnings,
                "summary": {
                    "role": (config.get("evolution") or {}).get("role"),
                    "pipeline": (config.get("evolution") or {}).get("pipeline"),
                    "recipe": (policy.get("experiment") or {}).get("recipe", ""),
                    "loop": (policy.get("experiment") or {}).get("loop", ""),
                    "target": (policy.get("experiment") or {}).get("target", ""),
                    "policy": _policy_summary(policy),
                }}
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _validate_recipe(root: Path, recipe_id: str, text: str) -> Dict[str, Any]:
    if not NAME_RE.match(recipe_id):
        return {"ok": False, "warnings": [],
                "errors": ["recipe id 只接受字母、数字与 . _ -"]}
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return {"ok": False, "errors": [f"YAML 语法错误：{exc}"], "warnings": []}
    if not isinstance(raw, dict):
        return {"ok": False, "errors": ["recipe 根节点必须是映射"], "warnings": []}
    with tempfile.TemporaryDirectory(prefix="rsi-recipe-") as temp:
        root_temp = Path(temp)
        directory = root_temp / "config" / "rsi" / "recipes"
        directory.mkdir(parents=True)
        (directory / (recipe_id + ".yaml")).write_text(text, encoding="utf-8")
        try:
            recipes = load_recipes(root_temp)
            recipe = recipes[recipe_id]
        except Exception as exc:
            message = str(exc).replace(str(root_temp), "<recipe>")
            return {"ok": False, "errors": [message], "warnings": []}
        warnings: List[str] = []
        loop = get_loop(recipe.loop)
        missing = [key for key in loop.params if key not in recipe.params]
        if missing:
            warnings.append(f"recipe 没写 {missing}；生效值会回落到循环默认值。")
        return {"ok": True, "errors": [], "warnings": warnings,
                "recipe": recipe.to_dict(), "loopParams": dict(loop.params),
                "budget": dict(recipe.budget)}


def action_validate(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    kind = str(payload.get("kind") or "")
    text = config_text(payload)
    if kind == "global":
        result = _validate_global(root, text)
    elif kind == "recipe":
        result = _validate_recipe(root, str(payload.get("id") or ""), text)
    else:
        raise PrepError("E_ARGS", f"未知的校验类型 {kind!r}")
    result["kind"] = kind
    return result


def action_save(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    kind = str(payload.get("kind") or "")
    if kind not in CONFIG_KINDS:
        raise PrepError("E_ARGS", f"只能保存 {list(CONFIG_KINDS)}，收到 {kind!r}")
    text = normalize_newlines(config_text(payload))
    if kind == "global":
        path = global_path(root)
    else:
        path = recipe_path(root, str(payload.get("id") or ""))
    lock = base / "workspace" / "locks" / (
        "config-" + sha256_text(rel_path(root, path))[:12])
    with log_lock(lock):
        current = read_text(path) if path.is_file() else ""
        current_sha = sha256_text(current)
        expected = str(payload.get("expectedSha") or "")
        if path.is_file() and not expected:
            return {"ok": False, "conflict": True, "currentSha": current_sha,
                    "errors": ["保存前先读取文件，带上打开时的 sha；避免覆盖并发修改。"]}
        if expected and expected != current_sha:
            return {"ok": False, "conflict": True,
                    "errors": ["文件在打开后被其他进程改过；先刷新再保存。"],
                    "currentSha": current_sha, "expectedSha": expected}
        result = action_validate(root, base, {"kind": kind, "id": payload.get("id"),
                                              "text": text})
        if not result.get("ok"):
            return result
        backup = _backup(base, path, current)
        atomic_write_text(path, text)
        result.update({"saved": rel_path(root, path), "sha256": sha256_text(text),
                       "backup": rel_path(root, backup) if backup else ""})
        return result


def _config_backup_rows(root: Path, base: Path, path: Path) -> List[Dict[str, Any]]:
    """只列出自动保存产生的配置备份；不把 prep 归档目录或任意文件当成备份。"""
    directory = base / "workspace" / "backups"
    suffix = "-" + path.name
    rows: List[Dict[str, Any]] = []
    if not directory.is_dir():
        return rows
    for item in sorted(directory.iterdir(), key=lambda entry: entry.name, reverse=True):
        name = item.name
        if not item.is_file() or not name.endswith(suffix):
            continue
        stamp = name[:-len(suffix)]
        if not re.fullmatch(r"\d{8}T\d{12}", stamp):
            continue
        try:
            text = read_text(item)
        except OSError:
            continue
        rows.append({"name": name, "path": rel_path(root, item),
                     "sha256": sha256_text(text), "bytes": len(text.encode("utf-8"))})
    return rows


def _config_target(root: Path, payload: Dict[str, Any]) -> Tuple[str, Path]:
    kind = str(payload.get("kind") or "")
    if kind not in CONFIG_KINDS:
        raise PrepError("E_ARGS", f"配置备份只支持 {list(CONFIG_KINDS)}，收到 {kind!r}")
    if kind == "global":
        return kind, global_path(root)
    return kind, recipe_path(root, str(payload.get("id") or ""))


def action_config_backups(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    kind, path = _config_target(root, payload)
    current = read_text(path) if path.is_file() else ""
    rows = _config_backup_rows(root, base, path)
    return {"ok": True, "kind": kind, "id": payload.get("id"),
            "path": rel_path(root, path), "currentSha": sha256_text(current),
            "backups": rows[:50], "total": len(rows)}


def action_config_restore(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    kind, path = _config_target(root, payload)
    name = str(payload.get("name") or "")
    suffix = "-" + path.name
    stamp = name[:-len(suffix)] if name.endswith(suffix) else ""
    if "/" in name or "\\" in name or not re.fullmatch(r"\d{8}T\d{12}", stamp):
        raise PrepError("E_ARGS", "备份名称无效；请从当前配置的备份列表里重新选择。")
    source = base / "workspace" / "backups" / name
    if not source.is_file():
        raise PrepError("E_BACKUP_NOT_FOUND", "找不到这份配置备份；请刷新备份列表后重试。")
    text = read_text(source)
    backup_sha = sha256_text(text)
    expected_backup = str(payload.get("backupSha") or "")
    if expected_backup and expected_backup != backup_sha:
        return {"ok": False, "conflict": True, "errors": ["备份文件在读取后发生变化；请刷新备份列表后重试。"]}
    lock = base / "workspace" / "locks" / (
        "config-" + sha256_text(rel_path(root, path))[:12])
    with log_lock(lock):
        current = read_text(path) if path.is_file() else ""
        current_sha = sha256_text(current)
        expected = str(payload.get("expectedSha") or "")
        if expected != current_sha:
            return {"ok": False, "conflict": True,
                    "errors": ["当前配置在打开后被其他进程改过；先刷新再恢复。"],
                    "currentSha": current_sha, "expectedSha": expected}
        result = action_validate(root, base, {"kind": kind, "id": payload.get("id"), "text": text})
        if not result.get("ok"):
            return result
        safety = _backup(base, path, current)
        atomic_write_text(path, text)
        result.update({"saved": rel_path(root, path), "sha256": sha256_text(text),
                       "backup": rel_path(root, safety) if safety else "", "restored": name})
        return result


def _archive_bundle_runtime(base: Path, bundle: Path) -> None:
    """覆盖实验配置包时先挪走上一轮 state/run/decisions，避免 init 撞已有状态。"""
    old = [bundle / "state.json", bundle / "run.json"]
    old.extend(sorted(bundle.glob("*.decisions.jsonl")))
    old = [path for path in old if path.is_file()]
    if not old:
        return
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
    target = base / "workspace" / "backups" / f"prep-{stamp}-{bundle.name}"
    target.mkdir(parents=True, exist_ok=True)
    for path in old:
        path.replace(target / path.name)


def _backup(base: Path, path: Path, text: str) -> Optional[Path]:
    if not text:
        return None
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
    target = base / "workspace" / "backups" / f"{stamp}-{path.name}"
    atomic_write_text(target, text)
    return target


# ---------------------------------------------------------------- 生效配置

def _layers(values: Dict[str, Dict[str, Any]],
            layer: Dict[str, Any], source: str) -> None:
    for key, value in (layer or {}).items():
        item = values.setdefault(key, {"value": value, "source": source,
                                       "layers": []})
        item["value"] = value
        item["source"] = source
        item["layers"].append({"source": source, "value": value})


def _detail(values: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{"key": key, "effective": item["value"], "source": item["source"],
             "layers": item["layers"]}
            for key, item in sorted(values.items())]


GOAL_PRESETS = {
    "tokens": {"label": "省 Token，质量不降", "dimension": "tokens"},
    "quality": {"label": "提高诊断正确率", "dimension": "tokens"},
    "calls": {"label": "减少工具调用，质量不降", "dimension": "calls"},
}


def _draft_policy(root: Path, draft: Dict[str, Any]) -> Dict[str, Any]:
    policy = load_config_policy(SC.load_config(root))
    preset = str(draft.get("goalPreset") or "")
    if preset and preset not in GOAL_PRESETS and preset != "custom":
        raise PrepError("E_ARGS", "未知的实验目标预设")
    if preset in GOAL_PRESETS:
        policy["objective"]["primary"] = "case_hit"
        policy["cost"].update(primary_dimension=GOAL_PRESETS[preset]["dimension"], delta=0)
        if preset != "quality":
            policy["cost"]["epsilon"] = 0.1
    validate_policy(policy)
    return policy


def action_effective(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    draft = payload.get("draft") if isinstance(payload.get("draft"), dict) else {}
    target_id = str(draft.get("target") or "")
    component = str(draft.get("component") or "")
    recipe_id = str(draft.get("recipe") or "")
    loop_id = str(draft.get("loop") or "")
    override = draft.get("override") if isinstance(draft.get("override"), dict) else {}
    override_params = override.get("params") if isinstance(override.get("params"), dict) else {}
    override_budget = override.get("budget") if isinstance(override.get("budget"), dict) else {}
    errors: List[str] = []

    config: Dict[str, Any] = {}
    policy: Dict[str, Any] = {}
    try:
        config = SC.load_config(root)
        policy = _draft_policy(root, draft)
    except Exception as exc:
        errors.append(str(exc))
    experiment = policy.get("experiment") or {}
    recipe = None
    if recipe_id:
        try:
            recipes = load_recipes(root)
            recipe = recipes.get(recipe_id)
            if recipe is None:
                errors.append(f"未知 recipe {recipe_id!r}")
        except Exception as exc:
            errors.append(str(exc))
    if not loop_id:
        loop_id = (recipe.loop if recipe else "") or str(experiment.get("loop") or "")
    loop = None
    if loop_id:
        try:
            loop = get_loop(loop_id)
        except ValueError as exc:
            errors.append(str(exc))
    if loop is not None and target_id and target_id not in loop.targets:
        errors.append(f"loop {loop.id} 不支持 target {target_id}")
    params: Dict[str, Dict[str, Any]] = {}
    budget: Dict[str, Dict[str, Any]] = {}
    if loop is not None:
        _layers(params, loop.params, "loops.registry 默认")
        if recipe is not None:
            if loop_id and recipe.loop != loop_id:
                errors.append(f"recipe {recipe.id} 的 loop 是 {recipe.loop}，不是 {loop_id}")
            _layers(params, recipe.params, f"recipe:{recipe.id}")
            _layers(budget, recipe.budget, f"recipe:{recipe.id}")
        else:
            # 与 init_session 一致：显式 recipe 优先，不再叠加 policy.experiment.loops。
            loops_cfg = experiment.get("loops") if isinstance(experiment.get("loops"), dict) else {}
            loop_cfg = loops_cfg.get(loop_id) if isinstance(loops_cfg.get(loop_id), dict) else {}
            if loop_cfg:
                _layers(params, loop_cfg.get("params") or {},
                        f"policy.experiment.loops.{loop_id}.params")
                _layers(budget, loop_cfg.get("budget") or {},
                        f"policy.experiment.loops.{loop_id}.budget")
        if override_params:
            _layers(params, override_params, "本次实验覆盖")
        if override_budget:
            _layers(budget, override_budget, "本次实验覆盖")
        for message in param_errors(loop, {key: item["value"] for key, item in params.items()}):
            errors.append(f"参数校验：{message}")
        if not budget:
            _layers(budget, {"target_runs": 12}, "循环默认（未显式配置）")
        for key, item in budget.items():
            if key not in BUDGET_KINDS:
                errors.append(f"budget.{key} 不是 {list(BUDGET_KINDS)}")
            elif item["value"] is not None and (
                    not isinstance(item["value"], int) or isinstance(item["value"], bool)
                    or item["value"] < 1):
                errors.append(f"budget.{key} 必须是正整数或 null")
    effective_params = {key: item["value"] for key, item in params.items()}
    effective_budget = {key: item["value"] for key, item in budget.items()}
    return {
        "ok": not errors,
        "errors": errors,
        "loop": loop_id,
        "target": target_id,
        "component": component,
        "recipe": recipe_id,
        "params": effective_params,
        "budget": effective_budget,
        "paramDetail": _detail(params),
        "budgetDetail": _detail(budget),
        "policy": _policy_summary(policy),
    }


# ---------------------------------------------------------------- 材料与约束

def _loop_rows_for_draft(root: Path, draft: Dict[str, Any]) -> List[Any]:
    rows = []
    recipe_id = str(draft.get("recipe") or "")
    loop_id = str(draft.get("loop") or "")
    if recipe_id:
        try:
            recipe = load_recipes(root).get(recipe_id)
        except Exception:
            recipe = None
        if recipe is not None:
            loop_id = recipe.loop
    if loop_id:
        try:
            rows.append(get_loop(loop_id))
        except ValueError:
            pass
    if draft.get("control") and not any(item.id == "baseline" for item in rows):
        rows.append(get_loop("baseline"))
    return rows


def action_materials(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    draft = payload.get("draft") if isinstance(payload.get("draft"), dict) else {}
    loops = _loop_rows_for_draft(root, draft)
    selection = draft.get("samples") if isinstance(draft.get("samples"), dict) else {}
    seed = draft.get("seed") if isinstance(draft.get("seed"), dict) else {}
    seed_text = str(seed.get("text") or "")
    target_id = str(draft.get("target") or "")
    component = str(draft.get("component") or "")
    scope_raw = draft.get("scopeRegions") or ([component] if component else [])
    if isinstance(scope_raw, str):
        scope_raw = [scope_raw]
    scope_regions = resolve_scope(scope_raw) if scope_raw else []
    effective = action_effective(root, base, {"draft": draft})
    rows: List[Dict[str, Any]] = []

    def add(material_id: str, label: str, state: str, status: str,
            detail: str = "", next_action: str = "") -> None:
        rows.append({"id": material_id, "label": label, "state": state,
                     "status": status, "detail": detail,
                     "nextAction": next_action})

    if seed_text.strip() or (isinstance(seed.get("files"), dict) and seed.get("files")):
        add("seed", "初始 candidate 文本", "required", "prepared",
            f"{len(seed_text)} 字符 · {sha256_text(seed_text)[:12]}…"
            if seed_text.strip() else f"{len(seed.get('files'))} 个文件")
    else:
        files = {}
        base_rev = str(draft.get("baseRev") or _git_head(root) or "")
        if scope_regions and base_rev:
            try:
                files = _scope_seed_files(
                    root, base_rev, scope_regions,
                    draft.get("scopeInclude"), draft.get("scopeExclude"))
            except PrepError:
                files = {}
        elif scope_regions:
            try:
                fallback = action_seed_files(
                    root, {"target": target_id, "component": component})["files"]
                files = {str(item.get("path")): "" for item in fallback
                         if isinstance(item, dict) and item.get("path")}
            except Exception:
                files = {}
        add("seed", "初始版本 C0", "required", "convertible" if files else "missing",
            f"{len(files)} 个初始文件，由固定基线自动建立" if files else "",
            "" if files else "无法从所选范围读取固定基线文件；请检查 Git 基线或缩小范围。")
    roles = sorted({role for loop in loops for role in loop.required_roles})
    # 搜索臂还需要一个共享评估角色（dev/eval）；ReAPO 只声明 train，准备页要补出来。
    if any(loop.kind == "search" for loop in loops) and not (set(roles) & {"dev", "eval"}):
        roles.append("eval")
    for role in roles:
        ids = selection.get(role) or []
        add(role, f"样本角色 {role}", "required",
            "prepared" if ids else "missing", f"{len(ids)} 条" if ids else "",
            "" if ids else f"在新建实验的样本角色区为 {role} 选择样本。")
    if target_id and scope_regions:
        spec = TARGETS.get(target_id)
        if spec is not None and target_id in {item.target_kind for item in scope_regions}:
            add("scope", "改动面", "required", "prepared",
                f"{target_id} · " + "、".join(item.id for item in scope_regions))
        else:
            add("scope", "改动面", "required", "missing", "",
                "target 与修改范围缺失或范围不包含该对象。")
    else:
        add("scope", "改动面", "required", "missing", "", "先选修改范围。")
    if target_id in TARGETS:
        spec = TARGETS[target_id]
        try:
            profile = get_eval_profile(spec.eval_profile_id)
            if profile.implemented:
                add("evaluator", "评测面", "required", "prepared",
                    f"{profile.id} · {profile.label}")
            else:
                add("evaluator", "评测面", "confirm", "confirm",
                    f"{profile.id} 未实现",
                    "运行时由执行会话判分，并在结论里标 exploratory。")
        except Exception as exc:
            add("evaluator", "评测面", "required", "missing", str(exc), "换 target。")
    if roles:
        leaks: List[str] = []
        inactive: List[str] = []
        fixed_roles = any(loop.fixed_roles for loop in loops)
        try:
            store = SampleStore(base=base)
            for role in roles:
                for sample_id in selection.get(role) or []:
                    try:
                        sample = store.require(str(sample_id))
                    except StoreError:
                        continue
                    if sample.purpose in ("test", "holdout") or (
                            fixed_roles and sample.purpose == "regression"):
                        leaks.append(str(sample_id))
                    elif sample.status != "active":
                        inactive.append(str(sample_id))
        except StoreError:
            pass
        if leaks:
            add("sample-scope", "样本用途隔离", "required", "missing",
                "受保护或测试用途样本进入搜索：" + "、".join(sorted(set(leaks))),
                "把 test/holdout（以及固定角色的 regression）样本移出搜索角色。")
        else:
            add("sample-scope", "样本用途隔离", "required", "prepared",
                "没有受保护用途样本进入搜索角色")
        if inactive:
            add("sample-status", "样本状态", "required", "missing",
                "未启用样本：" + "、".join(sorted(set(inactive))),
                "只有已启用的样本可以进入实验；请换用已启用的样本。")
    add("driver", "执行驱动", "confirm", "confirm", "由会话/subagent 执行动作",
        "确认驱动能完成 evaluate/reflect；不能时搜索会停在评估动作。")
    if effective.get("budget", {}).get("target_runs"):
        add("budget", "执行预算", "required", "prepared",
            f"target_runs={effective['budget']['target_runs']}")
    else:
        add("budget", "执行预算", "required", "missing", "", "在「配置」页设置预算。")
    for warning in effective.get("errors") or []:
        add("effective", "生效配置校验", "required", "missing", warning, "修正配置。")
    counts: Dict[str, int] = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    blocked = [row for row in rows if row["state"] == "required"
               and row["status"] == "missing"]
    if blocked:
        verdict = f"缺 {len(blocked)} 类必需材料"
    elif counts.get("confirm"):
        verdict = f"{counts['confirm']} 类需要人工确认"
    elif counts.get("convertible"):
        verdict = f"{counts['convertible']} 类可从已有文件转换"
    else:
        verdict = "没有缺失项"
    return {"ok": True, "schema": "rsi-materials-v1", "materials": rows,
            "summary": {"total": len(rows), "counts": counts, "blocked": len(blocked),
                        "ready": not blocked, "verdict": verdict},
            "effective": effective,
            "notes": ["状态按本次草稿与当前检出计算；缺材料时不要生成实验配置包。"]}


def action_protocol(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    draft = payload.get("draft") if isinstance(payload.get("draft"), dict) else {}
    target_id = str(draft.get("target") or "")
    component = str(draft.get("component") or "")
    if target_id not in TARGETS:
        raise PrepError("E_ARGS", f"未知 target {target_id!r}")
    spec = TARGETS[target_id]
    effective = action_effective(root, base, {"draft": draft})
    config = SC.load_config(root)
    policy = _draft_policy(root, draft)
    objective = policy.get("objective") or {}
    samples_policy = policy.get("samples") or {}
    autonomy = policy.get("autonomy") or {}
    cost = policy.get("cost") or {}
    profile = get_eval_profile(spec.eval_profile_id)
    items: List[Dict[str, Any]] = []

    def add(item_id: str, title: str, detail: str, kind: str, source: str) -> None:
        items.append({"id": item_id, "title": title, "detail": detail,
                      "kind": kind, "source": source,
                      "summary": detail if len(detail) <= 80 else detail[:80] + "…"})

    goal = str(draft.get("goal") or "").strip()
    add("goal", "实验目标", goal or "未填写",
        "instruction" if goal else "review", "本次实验")
    add("object", "优化对象",
        f"{spec.id} · {spec.change_surface}；目标组件：{component or '未填写'}",
        "enforced" if component else "review", f"TargetSpec({spec.id})")
    add("allowed", "允许修改范围", "、".join(spec.allowed_paths) or "未登记",
        "enforced", f"TargetSpec({spec.id}).allowed_paths")
    add("forbidden", "禁止修改范围", "、".join(spec.forbidden_paths) or "未登记",
        "enforced", f"TargetSpec({spec.id}).forbidden_paths")
    add("checks", "正确性要求", "、".join(spec.required_checks) or "未登记",
        "enforced", f"TargetSpec({spec.id}).required_checks")
    hard = objective.get("hard_constraints") or []
    add("hard", "硬约束", "、".join(str(item) for item in hard) or "未配置",
        "review", "sleuth.config.yaml · evolution.policy.objective")
    add("regression", "回归要求",
        f"core 回归目标 {samples_policy.get('core_regression', '未配置')} 条；"
        f"test 目标 {samples_policy.get('test', '未配置')} 条（搜索不可读 test）。",
        "review", "sleuth.config.yaml · evolution.policy.samples")
    # evolve.policy.load_config_policy 经 _load_raw 合并默认值并校验；使用生效策略的键。
    primary = objective.get("primary") or "未配置（evolution.policy.objective.primary）"
    dimension = cost.get("primary_dimension") or "未配置（evolution.policy.cost.primary_dimension）"
    delta = cost.get("delta")
    quality = ("质量不许下降（delta=0）" if delta == 0
               else f"允许的质量下降 delta={delta if delta is not None else '未配置'}")

    def cost_percent(key: str) -> str:
        value = cost.get(key)
        return f"{value * 100:g}%（{key}={value:g}）" if value is not None else "未配置"

    add("scoring", "评分方式",
        f"主指标 {primary}；评测面 {profile.id}"
        f"（{'已实现' if profile.implemented else '未实现'}）；主成本维度 {dimension}；"
        f"{quality}；主成本至少降低 {cost_percent('epsilon')}；"
        f"质量提升时成本上升上限 {cost_percent('B')}。",
        "enforced" if profile.implemented else "review",
        f"evaluator({profile.id}) + 生效策略（含默认值）")
    budget = effective.get("budget") or {}
    add("budget", "预算约束",
        "、".join(f"{key}={value}" for key, value in sorted(budget.items())) or "未设置",
        "enforced", "recipe / policy / 本次覆盖")
    roles = sorted((draft.get("samples") or {}).keys())
    add("visibility", "数据可见范围",
        f"本次声明的样本角色：{'、'.join(roles) or '未选择'}；test 不在搜索可见范围内。",
        "enforced", "ExperimentSpec.samples + loops.contract")
    add("isolation", "判定隔离",
        "程序只能确认 test 用途样本没有进入搜索角色，不能确认执行时是否读过测试答案。",
        "review", "实验流程约定")
    add("autonomy", "审批档位",
        f"{autonomy.get('default') or '未配置'}"
        f"（auto_merge={'开' if (autonomy.get('auto_merge') or {}).get('enabled') else '关'}）。",
        "review", "sleuth.config.yaml · evolution.policy.autonomy")
    for index, rule in enumerate(draft.get("userRules") or []):
        text = str(rule).strip()
        if text:
            add(f"user-{index}", "用户补充要求", text, "instruction", "本次实验")
    counts = {kind: sum(1 for item in items if item["kind"] == kind)
              for kind in ("enforced", "instruction", "review")}
    return {"ok": True, "schema": "rsi-protocol-v1", "items": items,
            "counts": counts,
            "notes": ["程序可强制的约束由现有校验与预算执行；准备页不新增门禁。",
                      "instruction 项会原样写进 AGENT-TASK.md。"]}


# ---------------------------------------------------------------- 生成实验配置包

def _safe_id(name: str, draft: Dict[str, Any]) -> str:
    raw = re.sub(r"[^A-Za-z0-9._-]+", "-", str(name or "")).strip("-._")
    if not raw or not NAME_RE.match(raw):
        raw = "prep-" + sha256_text(json.dumps(draft, ensure_ascii=False,
                                               sort_keys=True))[:12]
    return raw[:64]


TRACE_TARGET_LABEL = {
    "skill": "诊断说明", "knowledge": "知识条目",
    "tooling": "分析工具", "harness": "运行环境",
}
TRACE_LOOP_LABEL = {
    "baseline": "对照", "gepa": "GEPA", "reapo": "ReAPO",
    "skillopt": "SkillOpt", "loo": "留一审计",
}


def _trace_name(draft: Dict[str, Any], target: str, component: str, loop_id: str) -> str:
    """实验记录的短名：优先用户写的实验名，否则用对象、区域与算法拼一个可读名。"""
    given = str(draft.get("traceName") or draft.get("experimentName") or "").strip()
    if given:
        return given[:60]
    region = resolve_region(component)
    if region is not None:
        area = region.description.split("；")[0].strip()
    else:
        area = component.split(".")[-1].replace("_", " ")
    label = TRACE_TARGET_LABEL.get(target, target or "实验")
    algorithm = TRACE_LOOP_LABEL.get(loop_id, loop_id or "搜索")
    return ("{} · {} · {}".format(label, area or "实验", algorithm))[:60]


def _default_experiment_id(target: str, component: str, loop_id: str) -> str:
    tail = component.split(".")[-1].replace("_", "-")
    return _safe_id("{}-{}-{}".format(target or "experiment", tail, loop_id or "search"), {})


def _eval_role(selection: Dict[str, List[str]], requested: str) -> str:
    """原生只接受 dev/eval；没有就留空，由调用方报可照做的错误。"""
    if requested:
        return requested
    if selection.get("eval"):
        return "eval"
    if selection.get("dev"):
        return "dev"
    return ""


def _generate_policy(root: Path, base: Path, draft: Dict[str, Any]) -> Dict[str, Any]:
    policy_id = str(draft.get("policyId") or "")
    policy = PROPOSAL_POLICIES.get(policy_id)
    if policy is None:
        return {"ok": False, "errors": [f"未知非原生策略 {policy_id!r}"]}
    raw_path = str(draft.get("scenarioPath") or "")
    if not raw_path:
        return {"ok": False, "errors": ["非原生策略需要场景文件路径"]}
    try:
        scenario_path = inside(root, raw_path)
        if not scenario_path.is_file():
            return {"ok": False, "errors": [f"没有场景文件：{raw_path}"]}
        scenario_text = read_text(scenario_path)
        source_scenario_sha = sha256_text(scenario_text)
        scenario = yaml.safe_load(scenario_text)
        scenario_text = json.dumps(scenario, ensure_ascii=False, indent=2) + "\n"
    except (PrepError, yaml.YAMLError, TypeError) as exc:
        return {"ok": False, "errors": [f"场景文件读不出：{exc}"]}
    if not isinstance(scenario, dict):
        return {"ok": False, "errors": ["场景根节点必须是 JSON 对象"]}
    samples = scenario.get("samples")
    if not isinstance(samples, list) or not samples or not all(
            isinstance(item, str) and item for item in samples):
        return {"ok": False, "errors": ["场景 samples 必须是非空字符串数组"]}
    candidates = scenario.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return {"ok": False, "errors": ["场景 candidates 必须是非空数组"]}
    from evolve.proposals import ProposalError, validate_draft
    target_kind = str(scenario.get("target_kind") or "")
    for index, item in enumerate(candidates):
        if not isinstance(item, dict) or not isinstance(item.get("draft"), dict):
            return {"ok": False, "errors": [f"场景 candidates[{index}].draft 必须是对象"]}
        candidate = dict(item["draft"])
        candidate.setdefault("target_kind", target_kind)
        candidate.setdefault("target_component",
                             str(scenario.get("target_component") or ""))
        try:
            validate_draft(candidate, target_override=target_kind or None)
        except ProposalError as exc:
            return {"ok": False,
                    "errors": [f"场景 candidates[{index}] 校验失败：{exc}"]}
    if draft.get("_validateOnly"):
        return {"ok": True}
    prep_id = _safe_id(str(draft.get("experimentName") or ""), draft)
    bundle = base / "workspace" / "prep" / prep_id
    if bundle.exists() and any(bundle.iterdir()) and not draft.get("overwrite"):
        return {"ok": False, "exists": True,
                "errors": [f"实验配置包 {prep_id} 已存在；改名，或勾选覆盖同名实验配置包再生成。"]}
    scenario_file = bundle / "scenario.json"
    task_file = bundle / "AGENT-TASK.md"
    manifest_file = bundle / "manifest.json"
    command = (
        _python_cmd() + " scripts/evolve.py experiment search"
        + " --root " + _q(root)
        + " --scenario " + _q(scenario_file)
        + " --policy " + policy_id
        + " --archive " + _q(bundle / "proposals.jsonl")
    )
    goal = str(draft.get("goal") or "").strip() or "未填写"
    rules = [str(item).strip() for item in draft.get("userRules") or []
             if str(item).strip()]
    task = "\n".join([
        f"# 提案搜索任务：{prep_id}",
        "",
        f"> 策略：{policy['label']}（{policy_id}，非原生策略）",
        f"> 目标：{goal}",
        f"> 场景文件：`scenario.json`（冻结副本，来源 `{rel_path(root, scenario_path)}`）",
        "",
        "## 运行入口",
        "",
        "```bash",
        command,
        "```",
        "",
        "读 `proposals.jsonl` 取选中的提案；策略不生成 ExperimentSpec，也不走 `experiment arms`。",
        "场景里的 candidate 与分数必须已经由调用方准备并评估；本页不生成 candidate 内容。",
        "",
        "## 用户补充规则",
        "",
        *([f"- {rule}" for rule in rules] or ["- 无"]),
        "",
        "## 边界",
        "",
        "- 本任务卡不调用模型。",
        "- 结果写回同一份 `proposals.jsonl`；不要修改冻结的 `scenario.json`。",
        "",
    ])
    manifest = {
        "schema": PREP_SCHEMA,
        "kind": "policy",
        "attribution": workbench_attribution.binding(base, draft),
        "id": prep_id,
        "traceName": str(draft.get("traceName") or draft.get("experimentName") or prep_id)[:60],
        "traceId": prep_id,
        "policy": policy_id,
        "createdAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "root": str(root),
        "head": _git_head(root),
        "goal": goal,
        "userRules": rules,
        "scenarioSha256": sha256_text(scenario_text),
        "sourceScenario": rel_path(root, scenario_path),
        "sourceScenarioSha256": source_scenario_sha,
        "files": {
            "scenario": rel_path(root, scenario_file),
            "task": rel_path(root, task_file),
            "manifest": rel_path(root, manifest_file),
        },
    }
    atomic_write_text(scenario_file, scenario_text)
    atomic_write_text(task_file, task)
    atomic_write_text(manifest_file,
                      json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return {
        "ok": True,
        "kind": "policy",
        "schema": PREP_SCHEMA,
        "id": prep_id,
        "traceName": manifest["traceName"],
        "dir": rel_path(root, bundle),
        "absolute": str(bundle),
        "files": {
            "scenario": rel_path(root, scenario_file),
            "task": rel_path(root, task_file),
            "manifest": rel_path(root, manifest_file),
        },
        "commands": {"run": command},
        "warnings": [],
        "task": task,
        "manifest": manifest,
    }


def _generate_policy_batch(root, base, draft):
    paths = list(dict.fromkeys(str(path).strip() for path in draft.get("scenarioPaths", []) if str(path).strip()))
    if not paths or len(paths) > 20:
        return {"ok": False, "errors": ["请选择 1–20 个场景文件"]}
    if len(paths) == 1:
        return _generate_policy(root, base, dict(draft, scenarioPath=paths[0]))
    name = _safe_id(str(draft.get("experimentName") or ""), draft)[:50]
    drafts = [dict(draft, scenarioPath=path, experimentName=f"{name}-{index + 1:02d}") for index, path in enumerate(paths)]
    for item in drafts:
        checked = _generate_policy(root, base, dict(item, _validateOnly=True))
        if not checked.get("ok"):
            return checked
        bundle = base / "workspace" / "prep" / item["experimentName"]
        if bundle.exists() and any(bundle.iterdir()) and not draft.get("overwrite"):
            return {"ok": False, "errors": [f"场景实验包已存在：{item['experimentName']}，请改实验名"]}
    packages = [_generate_policy(root, base, item) for item in drafts]
    if any(not item.get("ok") for item in packages):
        return {"ok": False, "errors": ["部分场景生成失败，请检查已生成的实验包"], "packages": packages}
    primary = packages[0]
    batch = [{"id": item["id"], "sourcePath": path, "path": item["files"]["scenario"],
              "sha256": item["manifest"]["scenarioSha256"]} for path, item in zip(paths, packages)]
    task = "# 多场景实验\n\n按以下场景分别运行，结果分别保存。不同场景不合并分数，不跨场景选最优。\n\n" + "\n\n".join(item["task"] for item in packages)
    primary["manifest"]["batchScenarios"] = batch
    primary["task"] = task
    primary["scenarios"] = batch
    primary["commands"]["run"] = "\n".join(item["commands"]["run"] for item in packages)
    atomic_write_text(inside(root, primary["files"]["task"]), task)
    atomic_write_text(inside(root, primary["files"]["manifest"]), json.dumps(primary["manifest"], ensure_ascii=False, indent=2) + "\n")
    return primary


def action_scenario_files(root, base, payload):
    paths = list(root.glob("*.json")) + list(root.glob("*.yaml"))
    for directory in (root / "examples", root / "config" / "rsi", root / "experiments"):
        if directory.is_dir():
            for suffix in ("*.json", "*.yaml", "*.yml"):
                paths.extend(sorted(directory.rglob(suffix))[:200])
    rows = []
    for path in paths:
        try:
            relative = rel_path(root, path)
            path = inside(root, relative)
            if path.stat().st_size > SEED_LIMIT:
                continue
            document = yaml.safe_load(read_text(path))
            if isinstance(document, dict) and isinstance(document.get("candidates"), list) and document.get("samples"):
                rows.append({"path": relative, "candidates": len(document["candidates"]),
                             "target": str(document.get("target_kind") or "未记录")})
        except (OSError, ValueError, PrepError, yaml.YAMLError):
            continue
    return {"ok": True, "files": rows}


def _adopt_generated(root: Path, base: Path, bundle: Path, prep_id: str,
                     request_digest: str, draft: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """接回上一次已经写完的同一份生成请求；内容不完整就不认领。"""
    manifest = _read_json(bundle / "manifest.json")
    if not manifest or manifest.get("kind") != "experiment" \
            or manifest.get("id") != prep_id or not request_digest \
            or manifest.get("requestDigest") != request_digest:
        return None
    required = ("experiment.yaml", "seed.txt", "seed-files.json", "policy.yaml",
                "effective-config.json", "protocol.md", "AGENT-TASK.md", "manifest.json")
    if any(not (bundle / name).is_file() for name in required):
        return None
    try:
        spec_text = read_text(bundle / "experiment.yaml")
        policy_text = read_text(bundle / "policy.yaml")
        seed_text = read_text(bundle / "seed.txt")
        seed_files = json.loads(read_text(bundle / "seed-files.json"))
        if sha256_text(spec_text) != manifest.get("specSha256"):
            return None
        if sha256_text(policy_text) != manifest.get("policySha256"):
            return None
        if not isinstance(seed_files, dict) or any(
                not isinstance(key, str) or not isinstance(value, str)
                for key, value in seed_files.items()):
            return None
        if content_digest(seed_files, seed_text) != manifest.get("seedSha256"):
            return None
        spec = yaml.safe_load(spec_text)
        if not isinstance(spec, dict):
            return None
        ExperimentSpec.from_dict(spec).validate()
        task = read_text(bundle / "AGENT-TASK.md")
    except Exception:
        # 缺字段、坏 YAML、校验失败或读文件失败都按“不能接回”处理，
        # 不把程序错误伪装成恢复成功，也不覆盖磁盘上的原包。
        return None
    files = {
        "experiment": bundle / "experiment.yaml",
        "seed": bundle / "seed.txt",
        "seedFiles": bundle / "seed-files.json",
        "policy": bundle / "policy.yaml",
        "effective": bundle / "effective-config.json",
        "protocol": bundle / "protocol.md",
        "task": bundle / "AGENT-TASK.md",
        "manifest": bundle / "manifest.json",
    }
    commands = _commands(root, files["experiment"], bundle / "state.json", files["policy"])
    materials = action_materials(root, base, {"draft": draft})
    protocol = action_protocol(root, base, {"draft": draft})
    return {
        "ok": True,
        "recovered": True,
        "schema": PREP_SCHEMA,
        "id": prep_id,
        "traceName": str(manifest.get("traceName") or prep_id),
        "dir": rel_path(root, bundle),
        "absolute": str(bundle),
        "files": {key: rel_path(root, path) for key, path in files.items()},
        "spec": spec,
        "commands": commands,
        "materials": materials.get("summary") or {},
        "protocol": protocol.get("counts") or {},
        "warnings": list(manifest.get("warnings") or []),
        "task": task,
        "manifest": manifest,
    }


def action_generate(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    draft = payload.get("draft") if isinstance(payload.get("draft"), dict) else {}
    request_digest = _draft_request_digest(draft)
    parent_candidate = draft.get("parentCandidate")
    if parent_candidate:
        if draft.get("algorithmKind") == "policy":
            raise PrepError("E_CANDIDATE", "当前策略场景不支持从文本候选派生")
        if not isinstance(parent_candidate, dict):
            raise PrepError("E_CANDIDATE", "候选来源必须是对象")
        original = action_candidate_read(root, base, parent_candidate)
        if not original.get("ok") or not parent_candidate.get("textDigest"):
            raise PrepError("E_CANDIDATE", "来源候选不可读或版本不匹配，请重新选择候选")
        if str((draft.get("seed") or {}).get("text") or "") != original["text"]:
            raise PrepError("E_CANDIDATE", "种子已改变，不能标记为原候选的直接派生")
        if any(draft.get(key) != parent_candidate.get(key) for key in ("target", "component")):
            raise PrepError("E_CANDIDATE", "实验目标与来源候选不一致")
    try:
        attribution = workbench_attribution.binding(base, draft)
    except ValueError as exc:
        raise PrepError("E_ATTRIBUTION", str(exc)) from exc
    if str(draft.get("algorithmKind") or "loop") == "policy":
        if draft.get("scenarioPaths"):
            if not isinstance(draft["scenarioPaths"], list):
                raise PrepError("E_ARGS", "场景文件列表必须是数组")
            return _generate_policy_batch(root, base, draft)
        return _generate_policy(root, base, draft)
    target_id = str(draft.get("target") or "")
    component = str(draft.get("component") or "")
    errors: List[str] = []
    warnings: List[str] = []
    if target_id not in TARGETS:
        errors.append(f"未知 target {target_id!r}")
    scope_raw = draft.get("scopeRegions")
    if not scope_raw:
        scope_raw = [component] if component else []
    if isinstance(scope_raw, str):
        scope_raw = [scope_raw]
    scope_regions = resolve_scope(scope_raw) if scope_raw else []
    region = resolve_region(component)
    if region is None and scope_regions:
        component = scope_regions[0].id
        region = scope_regions[0]
    if region is None:
        errors.append(f"未知区域 {component!r}")
    elif not scope_regions:
        errors.append(f"修改范围 {component!r} 没有可解析的 Region")
    elif target_id not in {item.target_kind for item in scope_regions}:
        errors.append(
            f"修改范围 {','.join(item.id for item in scope_regions)} 不包含目标 {target_id}")
    effective = action_effective(root, base, {"draft": draft})
    errors.extend(effective.get("errors") or [])
    warnings.extend(effective.get("warnings") or [])
    if not effective.get("loop"):
        errors.append("没有选择搜索循环")
    selection = draft.get("samples") if isinstance(draft.get("samples"), dict) else {}
    selection = {role: [str(item) for item in ids]
                 for role, ids in selection.items() if ids}
    roles = {role for role, ids in selection.items() if ids}
    if not roles:
        errors.append("还没有选择实验样本；请在新建实验上方的样本角色区至少勾选一条。")
    for role in roles:
        if role not in SAMPLE_ROLES:
            errors.append(f"未知样本角色 {role!r}")
    loops = _loop_rows_for_draft(root, draft)
    required = {role for loop in loops for role in loop.required_roles}
    for role in sorted(required - roles):
        errors.append(f"缺少 {role} 角色样本")
    head = _git_head(root)
    base_rev = str(draft.get("baseRev") or head or "")
    seed = draft.get("seed") if isinstance(draft.get("seed"), dict) else {}
    seed_text = str(seed.get("text") or "")
    seed_files: Dict[str, str] = {}
    seed_source = "manual" if seed_text.strip() else "scope"
    seed_source_file = str(seed.get("path") or "")
    explicit_files = seed.get("files") if isinstance(seed.get("files"), dict) else {}
    scope_files: Dict[str, str] = {}
    scope_include: List[str] = []
    scope_exclude: List[str] = []
    try:
        scope_include = _normalize_scope_entries(draft.get("scopeInclude"), "额外路径")
        scope_exclude = _normalize_scope_entries(draft.get("scopeExclude"), "排除路径")
    except PrepError as exc:
        errors.append(str(exc))
    if scope_regions and base_rev:
        try:
            scope_files = _scope_seed_files(
                root, base_rev, scope_regions, scope_include, scope_exclude)
        except PrepError as exc:
            errors.append(str(exc))
    elif scope_regions and not (seed_text.strip() or explicit_files):
        errors.append("没有可用的固定 Git 基线，无法自动建立初始版本")
    if explicit_files:
        if any(not isinstance(key, str) or not isinstance(value, str)
               for key, value in explicit_files.items()):
            errors.append("初始多文件版本必须是路径到文本的映射")
        else:
            normalized_files: Dict[str, str] = {}
            for key, value in explicit_files.items():
                try:
                    path = _relative_scope_path(key, "初始文件路径")
                except PrepError as exc:
                    errors.append(str(exc))
                    continue
                if path in normalized_files:
                    errors.append(f"初始文件路径 {key} 与其他输入指向同一个仓库路径。")
                    continue
                if _scope_path_excluded(path, scope_exclude):
                    continue
                normalized_files[path] = str(value)
            seed_files = normalized_files
            seed_text = ""
            seed_source = "manual"
    elif seed_text.strip():
        if len(scope_files) > 1 and any(loop.supports_files for loop in loops):
            errors.append(
                "多文件范围不能只用手动单文本种子；请留空由固定基线自动建立 C0，"
                "或缩小到单文件范围")
        if len(seed_text.encode("utf-8")) > SEED_LIMIT:
            errors.append(f"种子文本超过 {SEED_LIMIT} 字节；先截取需要的行区间")
        if seed.get("path"):
            try:
                seed_path = inside(root, str(seed["path"]))
                allowed, why = _seed_allowed(root, target_id, component, seed_path)
                if not allowed:
                    errors.append(f"种子路径：{why}")
                if any(part.startswith(".") for part in Path(rel_path(root, seed_path)).parts):
                    errors.append("种子路径不接受隐藏目录或 .git/.s2-replay 内的文件")
            except PrepError as exc:
                errors.append(str(exc))
    else:
        if len(scope_files) == 1:
            seed_source_file = next(iter(scope_files))
            seed_text = scope_files[seed_source_file]
            seed_source = "scope"
        elif len(scope_files) > 1:
            if any(not loop.supports_files for loop in loops):
                errors.append("所选算法不支持多文件候选；请切换 GEPA 或缩小到单文件范围")
            seed_files = dict(scope_files)
            seed_source = "scope"
        elif not errors:
            errors.append("没有初始 candidate 文本，且无法从所选范围自动建立 C0")
    if seed_files:
        allowed_files = []
        for path in seed_files:
            if any(get_target(item.target_kind).artifact.allowed(path, item)
                   for item in scope_regions):
                allowed_files.append(path)
        bad = sorted(set(seed_files) - set(allowed_files))
        if bad:
            errors.append("初始文件不在授权范围内：" + "、".join(bad))
    if not seed_text.strip() and not seed_files:
        errors.append("没有初始 candidate 文本")
    if region is not None and seed_text:
        markers = [marker for item in scope_regions for marker in item.markers if marker]
        if markers and not any(marker in seed_text for marker in markers):
            warnings.append("种子文本没有出现区域标记；确认改动面是否选对。")
    try:
        store = SampleStore(base=base)
        fixed_roles = any(loop.fixed_roles for loop in loops)
        for role, ids in selection.items():
            for sample_id in ids:
                sample = store.require(sample_id)
                if sample.purpose in ("test", "holdout") or (
                        fixed_roles and sample.purpose == "regression"):
                    errors.append(f"{sample_id} 是 {sample.purpose} 用途，不能进入搜索角色")
                elif sample.purpose == "regression":
                    warnings.append(f"{sample_id} 是回归用途；确认它适合本次搜索。")
                if sample.status != "active":
                    errors.append(
                        f"{sample_id} 未启用（状态是 {sample.status}，不是 active），"
                        "不能进入搜索；请改用已启用的样本。")
    except StoreError as exc:
        errors.append(f"样本不存在：{exc}")

    eval_role = _eval_role(selection, str(draft.get("evalRole") or ""))
    if eval_role not in selection:
        errors.append(
            f"评估角色 {eval_role or '未选'} 没有对应样本；请在新建实验的样本角色区为 eval 或 dev 至少勾选一条。")
    fixed_loops = [loop for loop in loops if loop.fixed_roles]
    if fixed_loops:
        training = [sample_id for loop in fixed_loops
                    for role in loop.fixed_roles
                    for sample_id in (selection.get(role) or [])]
        try:
            guard_isolated_samples(
                SimpleNamespace(root=str(root)),
                training, selection.get(eval_role, []))
        except Exception as exc:
            errors.append(f"样本隔离：{exc}")
    loop_id = str(effective.get("loop") or "")
    arm_name = str(draft.get("armName") or loop_id or "candidate")
    if not NAME_RE.match(arm_name):
        errors.append("arm name 只接受字母、数字与 . _ -")
    override = draft.get("override") if isinstance(draft.get("override"), dict) else {}
    seed_value = (effective.get("params") or {}).get("seed")
    if override.get("seed"):
        seed_value = override.get("seed")
    try:
        seed_value = int(seed_value or 0)
    except (TypeError, ValueError):
        errors.append("随机种子必须是整数")
        seed_value = 0
    loop_kind = ""
    loop_spec = None
    try:
        loop_spec = get_loop(loop_id) if loop_id else None
        loop_kind = loop_spec.kind if loop_spec is not None else ""
    except ValueError:
        pass
    if loop_kind != "search":
        errors.append("主算法必须是搜索循环；baseline/control 配方只能在「加一条未改动基线对照臂」里使用，审计循环不能作为主算法。")
    arms: List[Dict[str, Any]] = []
    if draft.get("control") and loop_kind == "search":
        control_role = eval_role
        arms.append({
            "name": "control", "loop": "baseline",
            "budget": {"target_runs": max(1, len(selection.get(control_role) or []))},
            **({"roles": {"eval": control_role}} if control_role != "eval" else {}),
        })
    arm = {
        "name": arm_name, "loop": loop_id,
        "params": dict(effective.get("params") or {}),
        "budget": dict(effective.get("budget") or {}),
    }
    # 只有循环声明了 seed 才写进 arm；baseline 的 params 白名单为空，写 seed 会被 spec 拒绝。
    if loop_spec is not None and "seed" in loop_spec.params:
        arm["params"]["seed"] = seed_value
    if effective.get("recipe"):
        arm["recipe"] = str(effective["recipe"])
    arms.append(arm)
    experiment_name = str(draft.get("experimentName") or "").strip() \
        or _default_experiment_id(target_id, component, loop_id)
    trace_name = _trace_name(draft, target_id, component, loop_id)
    seed_meta = {
        "source": seed_source,
        "baseRev": base_rev,
        "regions": [item.id for item in scope_regions],
        "scopeInclude": list(scope_include),
        "scopeExclude": list(scope_exclude),
        "files": ({path: sha256_text(content) for path, content in seed_files.items()}
                  if seed_files else {}),
    }
    if seed_source_file and seed_text:
        seed_meta["path"] = seed_source_file
        seed_meta["sha256"] = sha256_text(seed_text)
    spec: Dict[str, Any] = {
        "id": _safe_id(experiment_name, draft),
        "target": target_id,
        "component": component,
        "composition": "parallel",
        "primary_arm": arm_name,
        "eval_role": eval_role,
        "seed_text": seed_text,
        "seed_files": seed_files,
        "seed_meta": seed_meta,
        "scope_regions": [item.id for item in scope_regions],
        "base_rev": base_rev,
        "seed": seed_value,
        "samples": selection,
        "arms": arms,
    }
    try:
        ExperimentSpec.from_dict(spec).validate()
    except Exception as exc:
        errors.append(f"ExperimentSpec 校验失败：{exc}")
    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings}

    prep_id = spec["id"]
    bundle = base / "workspace" / "prep" / prep_id
    if bundle.exists() and any(bundle.iterdir()):
        adopted = _adopt_generated(root, base, bundle, prep_id, request_digest, draft)
        if adopted is not None:
            return adopted
        if not draft.get("overwrite"):
            return {"ok": False, "exists": True,
                    "errors": [f"实验配置包 {prep_id} 已存在；改名，或勾选「覆盖同名实验配置包」再生成。"]}
        _archive_bundle_runtime(base, bundle)
    protocol = action_protocol(root, base, {"draft": draft})
    materials = action_materials(root, base, {"draft": draft})
    sample_digests = {}
    try:
        store = SampleStore(base=base)
        for ids in selection.values():
            for sample_id in ids:
                try:
                    sample_digests[sample_id] = sample_digest(store.require(sample_id))
                except StoreError:
                    sample_digests[sample_id] = None
    except StoreError:
        pass
    created = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    head = base_rev or _git_head(root)
    exploratory = (draft.get("goalPreset") not in GOAL_PRESETS
                   or bool(materials["summary"].get("blocked"))
                   or (bool(materials["summary"].get("counts", {}).get("confirm"))
                       and draft.get("confirmMaterials") is not True))
    spec["workbench"] = {"goalPreset": draft.get("goalPreset") or "custom",
                         "exploratory": exploratory}
    spec_text = _dump_yaml(spec)
    seed_sha = content_digest(seed_files, seed_text)
    policy_snapshot = _draft_policy(root, draft)
    policy_text = _dump_yaml(policy_snapshot)
    files = {
        "experiment": bundle / "experiment.yaml",
        "seed": bundle / "seed.txt",
        "seedFiles": bundle / "seed-files.json",
        "policy": bundle / "policy.yaml",
        "effective": bundle / "effective-config.json",
        "protocol": bundle / "protocol.md",
        "task": bundle / "AGENT-TASK.md",
        "manifest": bundle / "manifest.json",
    }
    state = bundle / "state.json"
    commands = _commands(root, files["experiment"], state, files["policy"])
    task = _task_markdown(draft, spec, protocol, materials, commands,
                          seed_sha, sample_digests, head)
    manifest = {
        "schema": PREP_SCHEMA,
        "id": prep_id,
        "kind": "experiment",
        "traceName": trace_name,
        "traceId": prep_id,
        "createdAt": created,
        "root": str(root),
        "head": head,
        "goal": str(draft.get("goal") or "").strip(),
        "goalPreset": draft.get("goalPreset") or "custom",
        "exploratory": exploratory,
        "materialConfirmation": draft.get("confirmMaterials") is True,
        "userRules": [str(item).strip() for item in draft.get("userRules") or []
                      if str(item).strip()],
        "specSha256": sha256_text(spec_text),
        "attribution": attribution,
        "parentCandidate": parent_candidate,
        "seedSha256": seed_sha,
        "baseRev": base_rev,
        "scopeRegions": [item.id for item in scope_regions],
        "scopeInclude": list(scope_include),
        "scopeExclude": list(scope_exclude),
        "seedFiles": ({path: sha256_text(content) for path, content in seed_files.items()}
                      if seed_files else {}),
        "policySha256": sha256_text(policy_text),
        "samples": sample_digests,
        "requestDigest": request_digest,
        "warnings": list(warnings),
        "configSha256": sha256_text(read_text(global_path(root)))
        if global_path(root).is_file() else "",
        "files": {key: rel_path(root, path) for key, path in files.items()},
    }
    atomic_write_text(files["experiment"], spec_text)
    atomic_write_text(files["seed"], seed_text)
    atomic_write_text(files["seedFiles"],
                      json.dumps(seed_files, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(files["policy"], policy_text)
    atomic_write_text(files["effective"],
                      json.dumps(effective, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(files["protocol"], _protocol_markdown(protocol))
    atomic_write_text(files["task"], task)
    atomic_write_text(files["manifest"],
                      json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return {
        "ok": True,
        "schema": PREP_SCHEMA,
        "id": prep_id,
        "traceName": trace_name,
        "dir": rel_path(root, bundle),
        "absolute": str(bundle),
        "files": {key: rel_path(root, path) for key, path in files.items()},
        "spec": spec,
        "commands": commands,
        "materials": materials["summary"],
        "protocol": protocol["counts"],
        "warnings": warnings,
        "task": task,
        "manifest": manifest,
    }


def _q(raw: Any) -> str:
    return '"' + str(raw).replace("\\", "/") + '"'


def _python_cmd() -> str:
    return "python" if sys.platform.startswith("win") else "python3"


def _commands(root: Path, spec_file: Path, state: Path,
              policy_file: Path) -> Dict[str, str]:
    python = _python_cmd()
    root_q = _q(root)
    spec_q = _q(spec_file)
    state_q = _q(state)
    policy_q = _q(policy_file)
    init = (
        python + " scripts/evolve.py experiment arms init --spec " + spec_q
        + " --state " + state_q + " --root " + root_q
        + " --policy " + policy_q
        + " --actor \"<执行者>\" --purpose \"<本次目的>\""
    )
    next_cmd = python + " scripts/evolve.py experiment arms next --state " + state_q
    apply_eval = (
        python + " scripts/evolve.py experiment arms apply --state " + state_q
        + " --kind evaluate --score <0 或 1> --feedback \"<失败原因或空>\""
    )
    apply_reflect = (
        python + " scripts/evolve.py experiment arms apply --state " + state_q
        + " --kind reflect --text-file <worker 输出文件>"
    )
    apply_merge = (
        python + " scripts/evolve.py experiment arms apply --state " + state_q
        + " --kind merge --text-file <worker 输出文件>"
    )
    apply_optimize = (
        python + " scripts/evolve.py experiment arms apply --state " + state_q
        + " --kind optimize --result-file <worker 输出 JSON>"
    )
    result = (
        python + " scripts/evolve.py experiment arms result --state " + state_q
        + " --root " + root_q
    )
    handoff = (
        python + " scripts/evolve.py experiment flow --root " + root_q
        + " --proposal <proposal.json>"
        + " --samples <样本文件路径> [<样本文件路径> …]"
        + " --output <输出目录> --judge <judge.json>"
        + " --runner-command '<runner argv JSON>'"
        + " --policy " + policy_q
        + " --actor \"<执行者>\" --purpose \"<本次验证目的>\""
        + " --source-experiment-id <arms result 的 experiment>"
        + " --source-run-id <candidate 所在 run_id>"
        + " --source-candidate-id <candidate id>"
    )
    return {"init": init, "next": next_cmd, "apply": apply_eval,
            "applyReflect": apply_reflect, "applyMerge": apply_merge,
            "applyOptimize": apply_optimize,
            "result": result, "handoff": handoff}


def _protocol_markdown(protocol: Dict[str, Any]) -> str:
    lines = ["# 实验约束", ""]
    for kind, title in (("enforced", "程序强制执行"),
                        ("instruction", "执行者需要遵守"),
                        ("review", "需要人工审核")):
        rows = [item for item in protocol["items"] if item["kind"] == kind]
        lines.append(f"## {title}")
        lines.append("")
        if not rows:
            lines.append("（没有这一类条目）")
            lines.append("")
            continue
        for item in rows:
            lines.append(f"- {item['title']}：{item['detail']}")
            lines.append(f"  来源：`{item['source']}`")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _task_markdown(draft: Dict[str, Any], spec: Dict[str, Any],
                   protocol: Dict[str, Any], materials: Dict[str, Any],
                   commands: Dict[str, str], seed_sha: str,
                   sample_digests: Dict[str, Optional[str]], head: str) -> str:
    goal = str(draft.get("goal") or "").strip() or "未填写"
    rules = [str(item).strip() for item in draft.get("userRules") or []
             if str(item).strip()]
    lines = [
        f"# 实验任务：{spec['id']}",
        "",
        f"> 目标：{goal}",
        f"> 目标预设：{GOAL_PRESETS.get(draft.get('goalPreset'), {}).get('label', '自定义探索')}；"
        f"用途：{'探索，不能据此直接采纳' if spec.get('workbench', {}).get('exploratory') else '准备验证，采纳仍需独立评估'}",
        f"> 修改范围：{spec['target']} · "
        + "、".join(spec.get("scope_regions") or [spec["component"]]),
        f"> 运行身份：{spec['id']} · 起始提交 {head or 'unknown'}",
        f"> 种子摘要：{seed_sha[:12]}…",
        (f"> 初始版本 C0：固定基线 {spec.get('base_rev') or head or 'unknown'} 上的 "
         f"{len(spec.get('seed_files') or {})} 个文件") if spec.get("seed_files") else "",
        "",
        "## 输入",
        "",
        f"- 搜索循环：{spec['arms'][-1]['loop']}（primary arm {spec['primary_arm']}）",
        f"- 样本角色：" + "、".join(
            f"{role} {len(ids)}" for role, ids in (spec.get("samples") or {}).items()),
        f"- 生效配置：`effective-config.json`；策略快照：`policy.yaml`；约束：`protocol.md`",
        "",
        "## 执行入口",
        "",
        "> 下面的命令由执行本次实验的 Agent 运行；用户不需要手动建状态、取动作或回写结果。",
        "",
        "```bash",
        "# 1. 建实验状态（在仓库根执行；Python 入口按仓库解析）",
        commands["init"],
        "",
        "# 2. 反复取动作：evaluate 用同一评测面评分，reflect 由 worker 子代理完成",
        commands["next"],
        commands["apply"],
        commands["applyReflect"],
        commands["applyMerge"],
        commands["applyOptimize"],
        "",
        "# 3. 读结果并写搜索记录",
        commands["result"],
        "```",
        "",
        "动作字段以 `next` 返回为准；`apply` 按该动作的 required 字段回写。"
        "多文件候选的动作会携带 `files`（路径到完整文本的映射）；"
        "`evaluate` 必须按完整文件快照评测，`reflect` 必须返回完整的 `files` 映射，"
        "不能只返回一个文件或只返回差异。",
        "动作协议见 `scripts/evolve/experiment_session.py`。",
        "",
        "## 交接验证",
        "",
        "从 `arms result` 取primary arm candidate，按 `ProposalEngine.add` 的 draft 结构准备"
        " `proposal.json`，再执行：",
        "",
        "```bash",
        commands["handoff"],
        "```",
        "",
        "`--samples` 是样本文件路径，不是 id；pilot 只接受 purpose: evaluation 的样本，"
        "core 里的 regression 样本不能直接交接。",
        "`--source-*` 三项要一起给；candidate 文本必须与搜索记录里的摘要一致。",
        "",
        "## 材料状态",
        "",
        "- " + str(materials["summary"].get("verdict") or ""),
    ]
    for row in materials.get("materials") or []:
        if row["status"] in ("missing", "confirm"):
            lines.append(f"- {row['label']}：{row['detail'] or row['nextAction']}")
    instruction = [item for item in protocol["items"] if item["kind"] == "instruction"]
    if instruction:
        lines += ["", "## 执行者要求", ""]
        for item in instruction:
            lines.append(f"- {item['title']}：{item['detail']}")
    review = [item for item in protocol["items"] if item["kind"] == "review"]
    if review:
        lines += ["", "## 需要人工确认", ""]
        for item in review:
            lines.append(f"- {item['title']}：{item['detail']}")
    if rules:
        lines += ["", "## 用户补充要求", ""]
        for rule in rules:
            lines.append(f"- {rule}")
    lines += [
        "",
        "## 边界",
        "",
        "- 本实验配置包不调用模型；执行动作由驱动会话或 subagent 完成。",
        "- 不要把 test 角色样本放进搜索；不要改评分器或样本取得更好读数。",
        "- 结果写回同一个 RSIStore；缺样本、缺成本或没跑完时 decision 用 insufficient。",
        "",
        f"样本摘要：`{json.dumps(sample_digests, ensure_ascii=False)}`",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------- 进行中的运行

RUN_PHASES = ("arm", "eval", "done")


def _normalized_path(path: Path) -> str:
    """比较用路径：分隔符统一成 /，Windows 下大小写不敏感。"""
    text = str(path.resolve()).replace("\\", "/")
    return text.casefold() if sys.platform.startswith("win") else text


def _inside_root(root: Path, path: Path) -> bool:
    root_text = _normalized_path(root).rstrip("/")
    path_text = _normalized_path(path)
    return path_text == root_text or path_text.startswith(root_text + "/")


def _nonempty_lines(path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return 0
    return sum(1 for line in text.splitlines() if line.strip())


def _run_state_problem(checkout: Path, raw_state: str) -> str:
    """state 必须落在检出根内且存在；否则给一句中文原因。"""
    if not raw_state:
        return "运行登记没有写 state 路径"
    state_path = Path(raw_state)
    if not state_path.is_absolute():
        state_path = checkout / state_path
    if not _inside_root(checkout, state_path):
        return f"state 路径不在检出 {checkout} 内：{state_path}"
    if not state_path.is_file():
        return f"state 文件不存在：{state_path}"
    return ""


def _run_arm_row(state: Dict[str, Any]) -> Tuple[str, str, int, int]:
    """当前臂：pending 上有就用它，否则按 arm_index 取 spec 的臂。

    一个臂收尾后 arm_index 已经指到下一个臂或等于臂数，此时没有当前
    loop。回退到最后一条真实 arm_results 记录的臂和算法，不用 spec
    猜一个没执行过的臂；没有记录时仍返回空。
    """
    spec = state.get("spec") if isinstance(state.get("spec"), dict) else {}
    arms = spec.get("arms") if isinstance(spec.get("arms"), list) else []
    try:
        index = int(state.get("arm_index") or 0)
    except (TypeError, ValueError):
        index = 0
    pending = state.get("pending") if isinstance(state.get("pending"), dict) else {}
    arm = str(pending.get("arm") or "")
    loop = str(pending.get("loop") or "")
    if (not arm or not loop) and 0 <= index < len(arms) and isinstance(arms[index], dict):
        arm = arm or str(arms[index].get("name") or "")
        loop = loop or str(arms[index].get("loop") or "")
    results = [item for item in state.get("arm_results") or [] if isinstance(item, dict)]
    if results:
        last = results[-1]
        last_arm = str(last.get("arm") or "")
        last_loop = str(last.get("loop") or "")
        if not last_loop and last_arm:
            last_loop = next((str(item.get("loop") or "") for item in arms
                              if isinstance(item, dict)
                              and str(item.get("name") or "") == last_arm), "")
        if not arm and last_arm:
            arm = last_arm
        if not loop and last_arm and last_arm == arm:
            loop = last_loop
        if arm == last_arm and not 0 <= index < len(arms):
            index = next((offset for offset, item in enumerate(arms)
                          if isinstance(item, dict)
                          and str(item.get("name") or "") == arm), index)
    return arm, loop, index, len(arms)


def _run_budget(state: Dict[str, Any]) -> Dict[str, Any]:
    spec = state.get("spec") if isinstance(state.get("spec"), dict) else {}
    arms = spec.get("arms") if isinstance(spec.get("arms"), list) else []
    rows: Dict[str, Any] = {}
    for arm in arms:
        if not isinstance(arm, dict):
            continue
        budget = arm.get("budget") if isinstance(arm.get("budget"), dict) else {}
        rows[str(arm.get("name") or "")] = {
            "target_runs": budget.get("target_runs"),
            "worker_calls": budget.get("worker_calls"),
            "tokens": budget.get("tokens"),
        }
    for result in state.get("arm_results") or []:
        if result.get("arm") in rows:
            rows[result["arm"]]["used"] = (result.get("budget") or {}).get("used", {})
    active = state.get("loop") or {}
    index = state.get("arm_index", 0)
    if active and 0 <= index < len(arms):
        rows[arms[index]["name"]]["used"] = ((active.get("state") or {}).get("budget") or {}).get("used", {})
    return rows


def _run_row(checkout: Path, bundle: Path, run: Dict[str, Any]) -> Dict[str, Any]:
    raw_state = str(run.get("state") or "")
    decisions = str(run.get("decisions") or "")
    if decisions and not Path(decisions).is_absolute():
        decisions_path = checkout / decisions
    else:
        decisions_path = Path(decisions) if decisions else None
    row: Dict[str, Any] = {
        "prepId": str(run.get("prep_id") or bundle.name),
        "spec": str(run.get("spec") or ""),
        "state": raw_state,
        "decisionsPath": decisions,
        "startedAt": str(run.get("started_at") or ""),
        "finishedAt": run.get("finished_at"),
        "eventId": run.get("event_id"),
        "stopReason": run.get("stop_reason"),
        "phase": "unknown",
        "arm": "",
        "loop": "",
        "armIndex": 0,
        "armCount": 0,
        "pendingKind": None,
        "pending": None,
        "automationMode": "manual",
        "paused": False,
        "waitingApproval": False,
        "actionKey": None,
        "agentSessionId": str(run.get("agent_session_id") or "") or None,
        "agentSessionBoundAt": run.get("agent_session_bound_at"),
        "decisions": _nonempty_lines(decisions_path) if decisions_path else 0,
        "target": "",
        "component": "",
        "budget": {},
        "datasetRoles": {},
        "startedEpoch": None,
        "stateError": None,
    }
    problem = _run_state_problem(checkout, raw_state)
    if problem:
        row["stateError"] = problem
        return row
    state_path = Path(raw_state)
    if not state_path.is_absolute():
        state_path = checkout / state_path
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        row["stateError"] = f"state 文件读不出：{exc}"
        return row
    if not isinstance(state, dict):
        row["stateError"] = "state 文件不是 JSON 对象"
        return row
    spec = state.get("spec") if isinstance(state.get("spec"), dict) else {}
    phase = str(state.get("phase") or "")
    row["phase"] = phase if phase in RUN_PHASES else "unknown"
    arm, loop, index, count = _run_arm_row(state)
    row["arm"] = arm
    row["loop"] = loop
    row["armIndex"] = index
    row["armCount"] = count
    pending = state.get("pending") if isinstance(state.get("pending"), dict) else {}
    action = pending.get("action") if isinstance(pending.get("action"), dict) else {}
    row["pendingKind"] = str(action.get("kind") or "") or None
    row["pending"] = pending or None
    automation = state.get("automation") if isinstance(state.get("automation"), dict) else {}
    row["automationMode"] = str(automation.get("mode") or "manual")
    row["executionError"] = automation.get("execution_error")
    row["paused"] = state.get("paused") is True
    if pending and row["pendingKind"]:
        content = json.dumps(pending, sort_keys=True, ensure_ascii=False)
        row["actionKey"] = hashlib.sha256(content.encode("utf-8")).hexdigest()
        row["waitingApproval"] = (row["pendingKind"] in automation.get("approvals", [])
                                  and state.get("approved_action") != row["actionKey"])
    row["target"] = str(spec.get("target") or "")
    row["component"] = str(spec.get("component") or "")
    row["budget"] = _run_budget(state)
    row["stopReason"] = state.get("stop_reason") or row.get("stopReason")
    row["stopped"] = state.get("stop_reason") in ("user_stop", "time_limit", "target_score")
    from evolve.cli.arms import _arm_candidates
    histories = list(state.get("arm_results") or [])
    try:
        session = ExperimentSession.from_dict(state)
        if session.loop is not None:
            histories.append(dict(session.loop.result(), arm=arm, loop=loop))
    except (ValueError, ExperimentError, KeyError, TypeError) as exc:
        row["stateError"] = f"实验状态无法恢复：{exc}"
        return row
    row["candidates"] = [candidate for history in histories
                         for candidate in _arm_candidates(history)]
    for candidate in row["candidates"]:
        texts = _candidate_texts(_candidate_scope(state, candidate.get("arm") or ""),
                                 candidate["candidate_id"])
        if len(texts) == 1:
            candidate["text"] = next(iter(texts))
    from difflib import unified_diff
    for candidate in row["candidates"]:
        parent = next((item for item in row["candidates"] if item.get("arm") == candidate.get("arm")
                       and item["candidate_id"] == candidate.get("parent")), None)
        if parent and "text" in parent and "text" in candidate:
            candidate["diff"] = "".join(unified_diff(parent["text"].splitlines(True),
                candidate["text"].splitlines(True), fromfile=parent["candidate_id"], tofile=candidate["candidate_id"]))
    row["decisionLog"] = []
    if decisions_path:
        try:
            decisions_path.resolve().relative_to(checkout.resolve())
            from evolve.loops.decisions import DecisionLog
            row["decisionLog"] = DecisionLog(decisions_path).last(100)
        except (OSError, ValueError) as exc:
            row["decisionLogError"] = str(exc)
    manifest = _read_json(bundle / "manifest.json") or {}
    row["name"] = str(manifest.get("traceName") or row["prepId"])
    row["elapsedSeconds"] = max(0, int((session.measurements.finished or __import__('time').time()) -
        session.automation.get("started_epoch", session.measurements.started)))
    best_id = session.loop.result().get("best_id") if session.loop is not None else None
    row["bestCandidate"] = next((item for item in row["candidates"]
        if item.get("arm") == arm and item.get("candidate_id") == best_id), None)
    dataset = state.get("dataset") if isinstance(state.get("dataset"), dict) else {}
    roles = dataset.get("roles") if isinstance(dataset.get("roles"), dict) else {}
    row["datasetRoles"] = {
        str(key): [str(item) for item in value] if isinstance(value, list) else []
        for key, value in roles.items()
    }
    measurements = state.get("measurements") if isinstance(state.get("measurements"), dict) else {}
    started = measurements.get("started")
    if isinstance(started, (int, float)) and not isinstance(started, bool):
        row["startedEpoch"] = float(started)
    return row


def _file_updated_at(path: Path) -> Optional[str]:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).replace(
            microsecond=0).isoformat()
    except OSError:
        return None


def _read_decisions_cursor(path: Optional[Path]) -> Dict[str, Any]:
    """Tolerant JSONL reader with a stable 1-based line cursor.

    The writer appends one line per record.  An incomplete trailing line (no
    newline yet, or a value that does not parse) is not consumed: the next
    poll sees it again once the writer finishes.  Cursor = the highest line
    number consumed, not the number of valid records.
    """
    result: Dict[str, Any] = {
        "records": [], "next": 0, "incomplete": False, "skipped": 0, "error": None,
    }
    if path is None:
        return result
    try:
        raw = path.read_bytes()
    except OSError as exc:
        result["error"] = str(exc)
        return result
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        text = raw.decode("utf-8", errors="replace")
        result["error"] = f"决策记录含有非 UTF-8 字节：{exc}"
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith(("\n", "\r")):
        result["incomplete"] = True
        complete = lines[:-1]
    else:
        complete = lines
    last_seq = 0
    for index, line in enumerate(complete, start=1):
        last_seq = index
        stripped = line.strip()
        if not stripped:
            continue
        try:
            record = json.loads(stripped)
        except json.JSONDecodeError:
            result["skipped"] += 1
            continue
        if not isinstance(record, dict):
            result["skipped"] += 1
            continue
        result["records"].append({"seq": index, "record": record})
    result["next"] = last_seq
    return result


def _monitor_arm_from_event(record: Dict[str, Any], experiment_id: str) -> str:
    arm = str(record.get("arm") or "")
    if arm:
        return arm
    run = str(record.get("run") or "")
    prefix = experiment_id + "/" if experiment_id else ""
    if prefix and run.startswith(prefix):
        return run[len(prefix):]
    return ""


def _event_parent_ids(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item)]
    if value is None:
        return []
    text = str(value)
    return [text] if text else []


def _monitor_event(entry: Dict[str, Any], experiment_id: str) -> Dict[str, Any]:
    seq = int(entry.get("seq") or 0)
    record = entry.get("record") or {}
    kind = str(record.get("kind") or "")
    event: Dict[str, Any] = {
        "seq": seq,
        "at": record.get("at") or None,
        "kind": kind,
        "arm": _monitor_arm_from_event(record, experiment_id) or None,
        "candidateId": str(record.get("candidate") or record.get("candidate_id")
                           or record.get("candidateId") or "") or None,
        "parentIds": _event_parent_ids(record.get("parent") or record.get("parent_ids")
                                       or record.get("parentIds")),
        "sampleId": str(record.get("sample_id") or record.get("sampleId") or "") or None,
        "score": record.get("score"),
        "tokens": record.get("tokens"),
        "reason": clip(record.get("reason") or "", 1000),
        "loop": str(record.get("loop") or "") or None,
        "runId": str(record.get("run") or "") or None,
        "actionKind": str(record.get("action_kind") or kind) or None,
        "eval": record.get("eval") is True,
    }
    for key in ("feedback", "usage", "action_id", "evaluation_id", "control"):
        if key in record:
            value = record[key]
            event[key] = value if key in ("usage", "control") else clip(value, 1000)
    return event


def _monitor_evaluations(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    seen: set = set()
    for event in events:
        if event.get("kind") != "evaluate":
            continue
        arm = str(event.get("arm") or "")
        candidate = str(event.get("candidateId") or "")
        sample = str(event.get("sampleId") or "")
        if not sample:
            continue
        scope = "eval" if event.get("eval") else "search"
        key = (scope, arm, candidate, sample)
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "evaluationId": f"{scope}:{arm or '-'}:{candidate or '-'}:{sample}",
            "scope": scope,
            "source": "decision_log",
            "at": event.get("at"),
            "arm": arm or None,
            "candidateId": candidate or None,
            "sampleId": sample,
            "score": event.get("score"),
            "tokens": event.get("tokens"),
            "seq": event.get("seq"),
        })
    return rows


def _monitor_fallback_evaluations(candidates: List[Dict[str, Any]],
                                  existing: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = list(existing)
    seen = {str(row.get("evaluationId") or "") for row in rows}
    for candidate in candidates:
        arm = str(candidate.get("arm") or "")
        candidate_id = str(candidate.get("candidateId") or "")
        for sample_id, score in sorted((candidate.get("scores") or {}).items()):
            key = f"{arm or '-'}:{candidate_id or '-'}:{sample_id}"
            evaluation_id = f"search:{key}"
            if evaluation_id in seen:
                continue
            seen.add(evaluation_id)
            rows.append({
                "evaluationId": evaluation_id, "scope": "search",
                "source": "candidate_scores", "at": None,
                "arm": arm or None, "candidateId": candidate_id or None,
                "sampleId": str(sample_id), "score": score, "tokens": None,
                "seq": None,
            })
    return rows


def _monitor_candidates(row: Dict[str, Any], state: Dict[str, Any],
                        arm_samples: Dict[str, List[str]],
                        best_by_arm: Dict[str, str],
                        arm_sources: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    sources = arm_sources if isinstance(arm_sources, dict) else {}
    for item in row.get("candidates") or []:
        arm = str(item.get("arm") or "")
        candidate_id = str(item.get("candidate_id") or "")
        parent_ids = _event_parent_ids(item.get("parent"))
        scores = {str(key): value for key, value in (item.get("scores") or {}).items()}
        samples = arm_samples.get(arm) or []
        total = len(samples) if samples else None
        evaluated = len(scores)
        if evaluated == 0:
            status = "pending"
        elif total is not None and evaluated < total:
            status = "evaluating"
        else:
            status = "evaluated"
        entry = {
            "arm": arm,
            "runId": str(item.get("run_id") or ""),
            "candidateId": candidate_id,
            "parentIds": parent_ids,
            "scores": scores,
            "meanScore": item.get("mean_score"),
            "evaluated": evaluated,
            "total": total,
            "status": status,
            "isInitial": candidate_id == "seed",
            "isBest": bool(best_by_arm.get(arm)) and best_by_arm.get(arm) == candidate_id,
            "textDigest": item.get("text_digest"),
            "files": list(item.get("files") or []),
            "hasText": bool(item.get("text")),
            "hasFiles": bool(item.get("files")),
            "hasDiff": bool(item.get("diff")),
        }
        source = sources.get(arm) if candidate_id == "seed" else None
        if isinstance(source, dict) and source:
            entry["inheritedFrom"] = {
                "arm": source.get("sourceArm"),
                "candidateId": source.get("sourceCandidateId"),
                "runId": source.get("sourceRunId"),
                "textDigest": source.get("textDigest"),
            }
        rows.append(entry)
    return rows


def _monitor_budget(state: Dict[str, Any]) -> Dict[str, Any]:
    spec = state.get("spec") if isinstance(state.get("spec"), dict) else {}
    arms = spec.get("arms") if isinstance(spec.get("arms"), list) else []
    limits = {"target_runs": 0, "worker_calls": 0, "tokens": 0}
    worker_known = True
    token_known = True
    for arm in arms:
        if not isinstance(arm, dict):
            continue
        budget = arm.get("budget") if isinstance(arm.get("budget"), dict) else {}
        limits["target_runs"] += int(budget.get("target_runs") or 0)
        if budget.get("worker_calls") is None:
            worker_known = False
        else:
            limits["worker_calls"] += int(budget.get("worker_calls") or 0)
        if budget.get("tokens") is None:
            token_known = False
        else:
            limits["tokens"] += int(budget.get("tokens") or 0)
    used = {"target_runs": 0, "worker_calls": 0, "tokens": 0}
    tokens_known = True
    for result in state.get("arm_results") or []:
        if not isinstance(result, dict):
            continue
        budget = result.get("budget") if isinstance(result.get("budget"), dict) else {}
        values = budget.get("used") if isinstance(budget.get("used"), dict) else {}
        used["target_runs"] += int(values.get("target_runs") or 0)
        used["target_runs"] += int(result.get("eval_calls") or 0)
        used["worker_calls"] += int(values.get("worker_calls") or 0)
        if "tokens" in values:
            used["tokens"] += int(values.get("tokens") or 0)
        else:
            tokens_known = False
    active = state.get("loop") if isinstance(state.get("loop"), dict) else {}
    active_values = ((active.get("state") or {}).get("budget") or {}).get("used") or {}
    if isinstance(active_values, dict) and active_values:
        used["target_runs"] += int(active_values.get("target_runs") or 0)
        used["worker_calls"] += int(active_values.get("worker_calls") or 0)
        if "tokens" in active_values:
            used["tokens"] += int(active_values.get("tokens") or 0)
        else:
            tokens_known = False
    eval_loop = state.get("eval_loop") if isinstance(state.get("eval_loop"), dict) else {}
    eval_values = ((eval_loop.get("state") or {}).get("budget") or {}).get("used") or {}
    if isinstance(eval_values, dict) and eval_values:
        used["target_runs"] += int(eval_values.get("target_runs") or 0)
        used["worker_calls"] += int(eval_values.get("worker_calls") or 0)
    automation = state.get("automation") if isinstance(state.get("automation"), dict) else {}
    automation_limits = automation.get("limits") if isinstance(automation.get("limits"), dict) else {}
    totals = {
        "target_runs": {"used": used["target_runs"], "limit": limits["target_runs"] or None},
        "worker_calls": {"used": used["worker_calls"],
                         "limit": limits["worker_calls"] if worker_known and limits["worker_calls"] else None},
        "tokens": {"used": used["tokens"] if tokens_known else None,
                   "limit": limits["tokens"] if token_known and limits["tokens"] else None},
    }
    missing = [] if tokens_known else ["tokens"]
    return {
        "arms": _run_budget(state),
        "totals": totals,
        "limits": {
            "max_seconds": automation_limits.get("max_seconds"),
            "target_score": automation_limits.get("target_score"),
        },
        "missing": missing,
    }


def _monitor_status(row: Dict[str, Any], state: Dict[str, Any]) -> str:
    automation = state.get("automation") if isinstance(state.get("automation"), dict) else {}
    if row.get("stateError"):
        return "unknown"
    if automation.get("execution_error"):
        return "failed"
    if state.get("phase") == "done" or row.get("finishedAt"):
        reason = str(state.get("stop_reason") or row.get("stopReason") or "")
        if reason and reason not in ("complete",):
            return "stopped"
        return "completed"
    if state.get("stop_reason"):
        return "stopped"
    if state.get("paused") is True:
        return "paused"
    if row.get("waitingApproval"):
        return "waiting_approval"
    if row.get("automationMode") in ("manual", "assisted") and not row.get("agentSessionId"):
        return "waiting_agent"
    if row.get("pendingKind") == "evaluate":
        return "waiting_result"
    if row.get("pendingKind"):
        return "running"
    if state.get("phase") in ("arm", "eval"):
        return "waiting_agent"
    return "unknown"


def action_run_monitor(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Read one run's live state, candidate tree, budget and event timeline.

    This is read-only aggregation over the existing run.json, state.json and
    decisions JSONL files.  The cursor is the line number consumed from the
    decisions file; passing it returns only newer events.
    """
    prep_id = str(payload.get("prepId") or "")
    if not NAME_RE.match(prep_id):
        return {"ok": False, "errors": ["实验标识不合法"]}
    run_id = str(payload.get("runId") or prep_id)
    if not NAME_RE.match(run_id):
        return {"ok": False, "errors": ["运行标识不合法"]}
    bundle = _prep_root(base) / prep_id
    run_path = bundle / "run.json"
    run = _read_json(run_path)
    if not run:
        return {"ok": False, "errors": [f"没有找到实验运行 {prep_id!r}"]}
    expected_id = str(run.get("prep_id") or prep_id)
    state_path_text = str(run.get("state") or "")
    state_path = Path(state_path_text)
    if state_path_text and not state_path.is_absolute():
        state_path = base.parent.parent / state_path_text
    if not state_path_text or not state_path.is_file():
        return {"ok": False, "errors": ["运行登记缺少可读取的 state 文件"]}
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"ok": False, "errors": [f"state 文件读不出：{exc}"]}
    if not isinstance(state, dict):
        return {"ok": False, "errors": ["state 文件不是 JSON 对象"]}
    spec = state.get("spec") if isinstance(state.get("spec"), dict) else {}
    experiment_id = str(spec.get("id") or expected_id)
    if run_id not in (prep_id, experiment_id):
        return {"ok": False, "errors": [f"runId {run_id!r} 不属于实验 {prep_id!r}"]}
    row = _run_row(base.parent.parent, bundle, run)
    decisions_text = str(run.get("decisions") or state.get("decisions_path") or "")
    decisions_path = Path(decisions_text) if decisions_text else None
    if decisions_path is not None and not decisions_path.is_absolute():
        decisions_path = base.parent.parent / decisions_path
    decisions = _read_decisions_cursor(decisions_path)
    cursor_raw = payload.get("cursor")
    full = cursor_raw in (None, "")
    cursor = None
    reset = False
    if not full:
        try:
            cursor = int(str(cursor_raw))
        except (TypeError, ValueError):
            full = True
            cursor = None
            reset = True
    if cursor is not None and cursor > decisions["next"]:
        # The log was archived, rotated or rebuilt: old cursor is meaningless.
        full = True
        reset = True
        cursor = None
    all_entries = decisions["records"]
    selected_entries = all_entries if full else [
        item for item in all_entries if int(item.get("seq") or 0) > cursor]
    if full and len(selected_entries) > 300:
        selected_entries = selected_entries[-300:]
    events = [_monitor_event(item, experiment_id) for item in selected_entries]

    arm_samples: Dict[str, List[str]] = {}
    best_by_arm: Dict[str, str] = {}
    arm_rows: List[Dict[str, Any]] = []
    for result in state.get("arm_results") or []:
        if not isinstance(result, dict):
            continue
        name = str(result.get("arm") or "")
        arm_samples[name] = [str(item) for item in (result.get("search_samples") or [])]
        if result.get("best_id"):
            best_by_arm[name] = str(result.get("best_id"))
        arm_rows.append({
            "arm": name, "loop": str(result.get("loop") or ""),
            "stopReason": result.get("stop_reason"),
            "bestId": result.get("best_id"), "bestScore": result.get("best_score"),
        })
    try:
        session = ExperimentSession.from_dict(state)
        if session.loop is not None:
            active_arm = row.get("arm") or ""
            active_result = session.loop.result()
            arm_samples.setdefault(active_arm, [str(item) for item in
                                                (active_result.get("search_samples") or [])])
            if active_result.get("best_id"):
                best_by_arm[active_arm] = str(active_result["best_id"])
            arm_rows.append({
                "arm": active_arm, "loop": row.get("loop") or "",
                "stopReason": None, "bestId": active_result.get("best_id"),
                "bestScore": active_result.get("best_score"), "active": True,
            })
    except (ValueError, ExperimentError, KeyError, TypeError):
        session = None

    arm_sources = (state.get("arm_seed_sources")
                   if isinstance(state.get("arm_seed_sources"), dict) else {})
    candidates = _monitor_candidates(row, state, arm_samples, best_by_arm, arm_sources)
    evaluations = _monitor_evaluations(events)
    if full:
        evaluations = _monitor_fallback_evaluations(candidates, evaluations)
    current_action = None
    pending = state.get("pending") if isinstance(state.get("pending"), dict) else {}
    action = pending.get("action") if isinstance(pending.get("action"), dict) else {}
    if pending and action:
        current_action = {
            "kind": action.get("kind"),
            "arm": pending.get("arm"),
            "loop": pending.get("loop"),
            "candidateId": action.get("candidate_id") or action.get("candidateId"),
            "sampleId": action.get("sample_id") or action.get("sampleId"),
            "actionKey": row.get("actionKey"),
            "waitingApproval": bool(row.get("waitingApproval")),
        }
    if current_action is not None:
        for entry in reversed(decisions["records"]):
            record = entry.get("record") if isinstance(entry, dict) else None
            if not isinstance(record, dict) or record.get("kind") != "action_issued":
                continue
            candidate = record.get("candidate") or record.get("candidate_id")
            sample = record.get("sample_id")
            if str(candidate or "") != str(current_action.get("candidateId") or ""):
                continue
            if current_action.get("sampleId") and str(sample or "") != str(current_action.get("sampleId")):
                continue
            if record.get("at"):
                current_action["startedAt"] = record.get("at")
                break
    updated_candidates = [
        _file_updated_at(path) for path in (run_path, state_path, decisions_path)
        if path is not None
    ]
    updated_candidates = [item for item in updated_candidates if item]
    updated_at = max(updated_candidates) if updated_candidates else None
    started_at = str(run.get("started_at") or "") or None
    if not started_at and row.get("startedEpoch") is not None:
        try:
            started_at = datetime.fromtimestamp(
                float(row["startedEpoch"]), tz=timezone.utc).replace(microsecond=0).isoformat()
        except (TypeError, ValueError, OverflowError, OSError):
            started_at = None
    seconds_since_update = None
    if updated_at:
        try:
            seconds_since_update = max(0, int(
                datetime.now(timezone.utc).timestamp()
                - datetime.fromisoformat(updated_at).timestamp()))
        except ValueError:
            seconds_since_update = None
    best_candidate = next((item for item in candidates if item.get("isBest")), None)
    algorithm_stop = None
    if row.get("phase") == "done":
        finished = [item for item in arm_rows if not item.get("active")]
        if finished:
            algorithm_stop = finished[-1].get("stopReason")
    heartbeat_at = run.get("last_heartbeat_at") or run.get("updated_at")
    heartbeat_age = None
    if heartbeat_at:
        try:
            heartbeat_age = max(0, int(
                datetime.now(timezone.utc).timestamp()
                - datetime.fromisoformat(str(heartbeat_at)).timestamp()))
        except ValueError:
            heartbeat_age = None
    update_delayed = bool(seconds_since_update is not None and seconds_since_update > 900)
    return {
        "ok": True,
        "schema": "rsi-run-monitor-v1",
        "experimentId": experiment_id,
        "runId": prep_id,
        "prepId": prep_id,
        "name": row.get("name") or prep_id,
        "agentSessionId": row.get("agentSessionId"),
        "agentSessionBoundAt": row.get("agentSessionBoundAt"),
        "automationMode": row.get("automationMode") or "manual",
        "status": _monitor_status(row, state),
        "phase": (current_action or {}).get("kind") or row.get("phase") or "unknown",
        "stage": row.get("phase"),
        "startedAt": started_at,
        "updatedAt": updated_at,
        "lastHeartbeatAt": heartbeat_at,
        "heartbeatAgeSeconds": heartbeat_age,
        "secondsSinceUpdate": seconds_since_update,
        "stale": update_delayed,
        "updateDelayed": update_delayed,
        "stopReason": state.get("stop_reason") or row.get("stopReason"),
        "algorithmStopReason": algorithm_stop,
        "paused": bool(row.get("paused")),
        "waitingApproval": bool(row.get("waitingApproval")),
        "actionKey": row.get("actionKey"),
        "stateError": row.get("stateError"),
        "executionError": row.get("executionError"),
        "target": row.get("target"),
        "component": row.get("component"),
        "loop": row.get("loop"),
        "arm": row.get("arm"),
        "arms": arm_rows,
        "budget": _monitor_budget(state),
        "datasetRoles": row.get("datasetRoles"),
        "currentAction": current_action,
        "bestCandidateId": (best_candidate or {}).get("candidateId"),
        "bestCandidate": best_candidate,
        "bestScore": (best_candidate or {}).get("meanScore"),
        "candidates": candidates,
        "evaluations": evaluations,
        "events": events,
        "eventCount": len(all_entries),
        "nextCursor": str(decisions["next"]),
        "cursorReset": reset,
        "full": bool(full),
        "warnings": [item for item in (decisions.get("error"),) if item],
        "incomplete": decisions.get("incomplete"),
        "skipped": decisions.get("skipped"),
    }


def _prep_root(base: Path) -> Path:
    return base / "workspace" / "prep"


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _prep_status(bundle: Path) -> str:
    run = _read_json(bundle / "run.json")
    if run:
        if run.get("finished_at") or run.get("finishedAt"):
            return "done"
        return "running"
    if (bundle / "state.json").is_file():
        return "running"
    return "new"


def _reuse_id(old_id: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    suffix = "-reuse-" + stamp
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", str(old_id or "prep")).strip("-._")
    stem = (stem or "prep")[:max(1, 64 - len(suffix))]
    return (stem + suffix)[:64]


def _prep_row(root: Path, base: Path, bundle: Path) -> Dict[str, Any]:
    manifest = _read_json(bundle / "manifest.json") or {}
    kind = str(manifest.get("kind") or "")
    if not kind:
        kind = "policy" if (bundle / "scenario.json").is_file() else "experiment"
    row: Dict[str, Any] = {
        "id": bundle.name,
        "kind": kind,
        "traceName": str(manifest.get("traceName") or bundle.name),
        "createdAt": str(manifest.get("createdAt") or ""),
        "loop": "",
        "policy": str(manifest.get("policy") or ""),
        "target": "",
        "component": "",
        "baseRev": str(manifest.get("baseRev") or manifest.get("head") or ""),
        "status": _prep_status(bundle),
        "files": dict(manifest.get("files") or {}),
        "broken": False,
        "errors": [],
        "path": rel_path(root, bundle),
    }
    if not row["createdAt"]:
        try:
            row["createdAt"] = datetime.fromtimestamp(
                bundle.stat().st_mtime, tz=timezone.utc).replace(
                    microsecond=0).isoformat()
        except OSError:
            pass
    if not manifest:
        row["broken"] = True
        row["errors"].append("缺 manifest.json")
    required = (["scenario.json", "AGENT-TASK.md", "manifest.json"]
                if kind == "policy" else
                ["experiment.yaml", "seed.txt", "policy.yaml", "protocol.md",
                 "AGENT-TASK.md", "manifest.json"])
    missing = [name for name in required if not (bundle / name).is_file()]
    if missing:
        row["broken"] = True
        row["errors"].append("缺文件：" + "、".join(missing))
    if kind == "experiment" and (bundle / "experiment.yaml").is_file():
        try:
            raw = yaml.safe_load(read_text(bundle / "experiment.yaml"))
            spec = ExperimentSpec.from_dict(raw if isinstance(raw, dict) else {})
            row["target"] = spec.target
            row["component"] = spec.component
            primary = spec.primary_arm or (spec.arms[0].name if spec.arms else "")
            arm = next((item for item in spec.arms if item.name == primary),
                       spec.arms[0] if spec.arms else None)
            row["loop"] = arm.loop if arm is not None else ""
        except Exception as exc:
            row["broken"] = True
            row["errors"].append(f"experiment.yaml 读不出：{exc}")
    if kind == "policy":
        row["loop"] = ""
        row["policy"] = row["policy"] or "alphaevolve"
        for item in manifest.get("batchScenarios") or []:
            try:
                path = inside(root, str(item["path"]))
                if not path.is_file() or sha256_text(read_text(path)) != item.get("sha256"):
                    raise ValueError("场景副本缺失或内容已变化")
            except (PrepError, OSError, ValueError, KeyError, TypeError) as exc:
                row["broken"] = True
                row["errors"].append("多场景输入校验失败：" + str(exc))
    return row


def _prep_commands_for(root: Path, base: Path, bundle: Path, kind: str,
                       row: Dict[str, Any]) -> Dict[str, str]:
    if kind == "policy":
        scenario = bundle / "scenario.json"
        policy = row.get("policy") or "alphaevolve"
        manifest = _read_json(bundle / "manifest.json") or {}
        if manifest.get("batchScenarios"):
            paths = [inside(root, str(item["path"])) for item in manifest["batchScenarios"]]
            return {"run": "\n".join(_python_cmd() + " scripts/evolve.py experiment search"
                     + " --root " + _q(root) + " --scenario " + _q(path) + " --policy " + policy
                     + " --archive " + _q(path.parent / "proposals.jsonl") for path in paths)}
        return {
            "run": _python_cmd() + " scripts/evolve.py experiment search"
                   + " --root " + _q(root)
                   + " --scenario " + _q(scenario)
                   + " --policy " + policy
                   + " --archive " + _q(bundle / "proposals.jsonl"),
        }
    return _commands(root, bundle / "experiment.yaml", bundle / "state.json",
                     bundle / "policy.yaml")


def action_preps(root: Path, base: Path) -> Dict[str, Any]:
    """列出当前检出运行时目录里的实验配置包；坏包也列，交给面板标损坏。"""
    prep_root = _prep_root(base)
    rows: List[Dict[str, Any]] = []
    if prep_root.is_dir():
        for bundle in sorted(prep_root.iterdir()):
            if not bundle.is_dir() or bundle.name.startswith("."):
                continue
            try:
                rows.append(_prep_row(root, base, bundle))
            except Exception as exc:
                rows.append({
                    "id": bundle.name, "kind": "unknown", "createdAt": "",
                    "loop": "", "policy": "", "target": "", "component": "",
                    "status": "unknown", "files": {}, "broken": True,
                    "errors": [f"读取失败：{exc}"],
                    "path": rel_path(root, bundle),
                })
    rows.sort(key=lambda item: str(item.get("createdAt") or ""), reverse=True)
    return {"ok": True, "schema": PREP_SCHEMA, "preps": rows,
            "root": str(root), "base": str(base)}


def action_prep_load(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    prep_id = str(payload.get("id") or "")
    if not NAME_RE.match(prep_id):
        return {"ok": False, "errors": ["实验配置包 id 不合法"]}
    prep_root = _prep_root(base).resolve()
    bundle = (prep_root / prep_id).resolve()
    if bundle.parent != prep_root or not bundle.is_dir():
        return {"ok": False, "errors": [f"没有实验配置包 {prep_id!r}"]}
    row = _prep_row(root, base, bundle)
    if row["broken"]:
        return {"ok": False, "errors": row["errors"], "prep": row}
    manifest = _read_json(bundle / "manifest.json") or {}
    kind = str(row.get("kind") or "experiment")
    warnings: List[str] = []
    if kind == "policy":
        scenario_path = bundle / "scenario.json"
        source = str(manifest.get("sourceScenario") or "")
        source_path = None
        if source:
            try:
                candidate = inside(root, source)
                if candidate.is_file():
                    source_path = candidate
            except PrepError:
                source_path = None
        if source_path is None:
            warnings.append("原场景文件不存在，使用包内冻结副本。")
        else:
            warnings.append("恢复包内冻结的场景副本，不以当前源文件替换历史输入。")
        scenario = _read_json(scenario_path) or {}
        draft = {
            "experimentName": _reuse_id(prep_id),
            "target": str(scenario.get("target_kind") or "skill"),
            "component": str(scenario.get("target_component") or ""),
            "algorithmKind": "policy",
            "policyId": str(manifest.get("policy") or "alphaevolve"),
            "scenarioPath": rel_path(root, scenario_path),
            "loop": "", "recipe": "", "seed": {}, "samples": {},
            "override": {"params": {}, "budget": {}, "seed": 0},
            "control": False, "evalRole": "",
            "goal": str(manifest.get("goal") or ""),
            "userRules": list(manifest.get("userRules") or []),
        }
    else:
        try:
            raw = yaml.safe_load(read_text(bundle / "experiment.yaml"))
            spec = ExperimentSpec.from_dict(raw if isinstance(raw, dict) else {})
            spec.validate()
        except Exception as exc:
            return {"ok": False, "errors": [f"experiment.yaml 校验失败：{exc}"],
                    "prep": row}
        primary = spec.primary_arm or (spec.arms[0].name if spec.arms else "")
        arm = next((item for item in spec.arms if item.name == primary),
                   spec.arms[0] if spec.arms else None)
        if arm is None:
            return {"ok": False, "errors": ["实验配置包没有 arm"], "prep": row}
        seed_text = read_text(bundle / "seed.txt")
        seed_files = spec.seed_files or (_read_json(bundle / "seed-files.json") or {})
        if not isinstance(seed_files, dict):
            seed_files = {}
        draft = {
            "experimentName": _reuse_id(prep_id),
            "target": spec.target,
            "component": spec.component,
            "algorithmKind": "loop",
            "policyId": "",
            "scenarioPath": "",
            "loop": arm.loop,
            "recipe": str(arm.recipe or ""),
            "seed": ({"kind": "inline", "text": seed_text}
                     if seed_text or not seed_files
                     else {"kind": "files", "files": dict(seed_files)}),
            "scopeRegions": list(spec.scope_regions or [spec.component]),
            "scopeInclude": list((spec.seed_meta or {}).get("scopeInclude")
                                 or manifest.get("scopeInclude") or []),
            "scopeExclude": list((spec.seed_meta or {}).get("scopeExclude")
                                 or manifest.get("scopeExclude") or []),
            "baseRev": spec.base_rev or str(manifest.get("baseRev") or ""),
            "samples": {key: list(value) for key, value in spec.samples.items()},
            "override": {
                "params": dict(arm.params),
                "budget": dict(arm.budget),
                "seed": int(spec.seed or 0),
            },
            "control": any(item.name == "control" and item.loop == "baseline"
                           for item in spec.arms),
            "evalRole": spec.eval_role,
            "goal": str(manifest.get("goal") or ""),
            "userRules": list(manifest.get("userRules") or []),
        }
        # 运行时长与目标分数是用户当时设置的运行上限，不携带运行身份。
        recorded_state = _read_json(bundle / "state.json") or {}
        recorded_automation = recorded_state.get("automation") if isinstance(
            recorded_state.get("automation"), dict) else {}
        recorded_limits = recorded_automation.get("limits") if isinstance(
            recorded_automation.get("limits"), dict) else {}
        max_seconds = recorded_limits.get("max_seconds")
        if isinstance(max_seconds, (int, float)) and not isinstance(max_seconds, bool) \
                and max_seconds > 0:
            draft["maxSeconds"] = max_seconds
        target_score = recorded_limits.get("target_score")
        if isinstance(target_score, (int, float)) and not isinstance(target_score, bool) \
                and 0 <= target_score <= 1:
            draft["targetScore"] = target_score
        seen = set()
        try:
            store = SampleStore(base=base)
            for ids in spec.samples.values():
                for sample_id in ids:
                    if sample_id in seen:
                        continue
                    seen.add(sample_id)
                    try:
                        store.require(sample_id)
                    except StoreError:
                        warnings.append(f"样本 {sample_id} 已不在样本库，载入后需要重选。")
        except StoreError:
            pass
    if manifest.get("batchScenarios"):
        draft["scenarioPaths"] = [item["path"] for item in manifest["batchScenarios"]]
        warnings.append("已恢复多个场景的冻结副本；每个场景独立运行，不混合分数。")
    draft["goalPreset"] = manifest.get("goalPreset") or "custom"
    if payload.get("reuse") is False:
        draft["experimentName"] = prep_id
    recorded_attribution = manifest.get("attribution")
    if isinstance(manifest.get("parentCandidate"), dict):
        draft["parentCandidate"] = manifest["parentCandidate"]
    if isinstance(recorded_attribution, dict):
        draft["attribution"] = {key: recorded_attribution.get(key)
                                for key in ("id", "snapshotId", "sourceId")}
    files = row.get("files") or {}
    task_path = bundle / "AGENT-TASK.md"
    task = read_text(task_path) if task_path.is_file() else ""
    commands = _prep_commands_for(root, base, bundle, kind, row)
    package = {
        "ok": True, "kind": kind, "id": prep_id,
        "dir": rel_path(root, bundle), "absolute": str(bundle),
        "files": files, "commands": commands, "task": task,
        "manifest": manifest, "schema": PREP_SCHEMA,
    }
    recorded_revision = str(manifest.get("baseRev") or manifest.get("head") or "")
    current_revision = _git_head(root)
    revision_changed = bool(recorded_revision and current_revision
                            and recorded_revision != current_revision)
    version = {
        "baseRev": recorded_revision,
        "currentRev": current_revision,
        "changed": revision_changed,
    }
    package["version"] = version
    if not recorded_revision:
        warnings.append("执行包未记录生成版本，无法判断当前检出是否变化。")
    elif not current_revision:
        warnings.append("当前检出读不到 Git 版本，无法核对执行包是否来自同一版本。")
    elif revision_changed:
        warnings.append(
            f"版本已变化：执行包基于提交 {recorded_revision[:12]}；当前检出 "
            f"{current_revision[:12]}。恢复的是当时保存的字段、文件范围、样本、参数与预算；"
            "不会恢复旧运行状态或会话。重新生成仍以原提交为初始基线。")
    return {"ok": True, "schema": PREP_SCHEMA, "prep": row, "draft": draft,
            "package": package, "version": version, "warnings": warnings}


def action_runs(root: Path, base: Path) -> Dict[str, Any]:
    """扫描实验配置包的 ``run.json``，给面板读进行中的运行；坏掉的一条只跳过。"""
    checkout = base.parent.parent
    runs: List[Dict[str, Any]] = []
    for path in sorted((base / "workspace" / "prep").glob("*/run.json")):
        try:
            run = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(run, dict):
            continue
        runs.append(_run_row(checkout, path.parent, run))
    runs.sort(key=lambda row: str(row.get("startedAt") or ""), reverse=True)
    return {
        "source": {"base": str(base)},
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "runs": runs,
    }


def _run_start_sample_errors(base: Path, spec: ExperimentSpec,
                             manifest: Dict[str, Any]) -> List[str]:
    """启动前按当前样本库复核执行包里的样本，避免使用缺失、未启用或被改过的数据。"""
    store = SampleStore(base=base)
    recorded = manifest.get("samples") if isinstance(manifest.get("samples"), dict) else {}
    fixed_roles = any(get_loop(arm.loop).fixed_roles for arm in spec.arms)
    status_labels = {"candidate": "候选", "retired": "已退休"}
    errors: List[str] = []
    seen = set()
    for ids in spec.samples.values():
        for raw_id in ids:
            sample_id = str(raw_id)
            if sample_id in seen:
                continue
            seen.add(sample_id)
            try:
                sample = store.require(sample_id)
            except StoreError:
                errors.append(
                    f"样本 {sample_id} 已缺失：样本库里找不到它，不能启动本次实验；"
                    "请恢复该样本，或重新选择可用的已启用样本后生成执行包。")
                continue
            if sample.status != "active":
                label = status_labels.get(sample.status, sample.status)
                errors.append(
                    f"样本 {sample_id} 未启用（当前状态：{label}），不能进入本次实验；"
                    "请改用已启用的样本。")
            if sample.purpose in ("test", "holdout") or (
                    fixed_roles and sample.purpose == "regression"):
                errors.append(
                    f"样本 {sample_id} 的用途是 {sample.purpose}，与当前算法的样本角色不兼容，"
                    "不能进入搜索；请改用用途适用的已启用样本。")
            expected = recorded.get(sample_id)
            if not isinstance(expected, str) or not expected:
                errors.append(
                    f"执行包没有记录样本 {sample_id} 的内容摘要，无法确认内容一致；"
                    "请重新生成执行包。")
            elif sample_digest(sample) != expected:
                errors.append(
                    f"样本 {sample_id} 的内容摘要已变（哈希变化），与生成执行包时不一致，"
                    "不能启动；请重新生成执行包，或恢复原样本内容后再试。")
    return errors


def _run_start_matches(state: Dict[str, Any], payload: Dict[str, Any]) -> bool:
    """重试只有沿用同一套启动设置时才接回，不悄悄改执行方式或上限。"""
    automation = state.get("automation") if isinstance(state.get("automation"), dict) else {}
    mode = str(payload.get("mode") or "manual")
    if str(automation.get("mode") or "manual") != mode:
        return False
    approvals = list(dict.fromkeys(
        (payload.get("approvals") or []) if mode == "assisted" else []))
    if list(automation.get("approvals") or []) != approvals:
        return False
    limits = automation.get("limits") if isinstance(automation.get("limits"), dict) else {}
    for field, key in (("maxSeconds", "max_seconds"), ("targetScore", "target_score")):
        recorded = limits.get(key)
        requested = payload.get(field)
        if requested in (None, ""):
            requested = None
        if (recorded is None) != (requested is None):
            return False
        if recorded is not None:
            try:
                if float(recorded) != float(requested):
                    return False
            except (TypeError, ValueError):
                return False
    return True


def _registration_problem(run: Dict[str, Any], state: Dict[str, Any], session: ExperimentSession,
                          bundle: Path, prep_id: str, root: Path) -> str:
    """已有 run.json 必须能指回同一个包、同一份 state 和同一个起始时刻。"""
    if str(run.get("schema") or "") != "rsi-run-registration-v1":
        return "运行登记的 schema 不是 rsi-run-registration-v1"
    if str(run.get("prep_id") or "") != prep_id:
        return "运行登记属于别的执行包"
    if str(run.get("experiment_id") or "") != str((state.get("spec") or {}).get("id") or ""):
        return "运行登记里的实验标识与状态不一致"
    expected = {
        "state": (bundle / "state.json").resolve(),
        "spec": (bundle / "experiment.yaml").resolve(),
        "root": root.resolve(),
    }
    for key, path in expected.items():
        raw = str(run.get(key) or "")
        try:
            if not raw or Path(raw).resolve() != path:
                return f"运行登记的 {key} 路径与这个执行包不一致"
        except (OSError, ValueError):
            return f"运行登记的 {key} 路径无法解析"
    decisions = str(Path(session.decisions_path).resolve()) if session.decisions_path else ""
    if str(run.get("decisions") or "") != decisions:
        return "运行登记的决策记录路径与状态不一致"
    started = str((state.get("prep") or {}).get("started_at") or "")
    if not started or str(run.get("started_at") or "") != started:
        return "运行登记与状态的起始时刻不一致"
    return ""


def _existing_run_start(root: Path, base: Path, bundle: Path, prep_id: str,
                        payload: Dict[str, Any]) -> Dict[str, Any]:
    """已有状态时只接回或补写缺失的 run.json，绝不再次初始化实验。"""
    state_path = bundle / "state.json"
    run_path = bundle / "run.json"
    if not state_path.is_file():
        return {"ok": False,
                "errors": ["已有运行登记但状态文件缺失；没有改动已有文件，请检查执行包。"]}
    with log_lock(Path(str(state_path) + ".lock")) as locked:
        if not locked:
            return {"ok": False, "errors": ["运行状态锁不可用，没有改动已有文件"]}
        if not state_path.is_file():
            return {"ok": False,
                    "errors": ["已有运行登记但状态文件缺失；没有改动已有文件，请检查执行包。"]}
        state = _read_json(state_path)
        if state is None:
            return {"ok": False,
                    "errors": ["已有运行状态文件但读不出 JSON 对象；没有改动已有文件，请检查执行包。"]}
        if state.get("state_schema") != EXPERIMENT_STATE_SCHEMA:
            return {"ok": False,
                    "errors": ["已有运行状态不是可恢复的 rsi-experiment-v1；没有改动已有文件，请检查执行包。"]}
        try:
            session = ExperimentSession.from_dict(state)
        except (ExperimentError, ValueError, KeyError, TypeError) as exc:
            return {"ok": False,
                    "errors": [f"已有运行状态无法校验：{exc}；没有改动已有文件，请检查执行包。"]}
        recorded = state.get("prep") if isinstance(state.get("prep"), dict) else {}
        if str(recorded.get("id") or "") != prep_id \
                or str(Path(str(recorded.get("bundle") or "")).resolve()) != str(bundle.resolve()) \
                or str(Path(str(recorded.get("spec") or "")).resolve()) \
                != str((bundle / "experiment.yaml").resolve()) \
                or str(Path(str(recorded.get("manifest") or "")).resolve()) \
                != str((bundle / "manifest.json").resolve()) \
                or not str(recorded.get("started_at") or ""):
            return {"ok": False,
                    "errors": ["已有运行状态不属于这个执行包，或缺少可核对的登记字段；没有改动已有文件，请检查执行包。"]}
        manifest = _read_json(bundle / "manifest.json")
        if not manifest or manifest.get("kind") != "experiment" \
                or str(manifest.get("id") or "") != prep_id:
            return {"ok": False,
                    "errors": ["执行包缺少与运行状态匹配的 manifest.json；没有改动已有文件，请检查执行包。"]}
        if not _run_start_matches(state, payload):
            return {"ok": False,
                    "errors": ["这个执行包已有运行状态，但执行方式或运行上限与本次不同；没有改动已有状态。"
                               "请从运行列表查看或恢复；需要不同设置时请新建实验。"]}
        if run_path.exists():
            run = _read_json(run_path)
            if run is None:
                return {"ok": False,
                        "errors": ["运行登记文件存在但读不出 JSON 对象；没有改动已有文件，请检查执行包。"]}
            problem = _registration_problem(run, state, session, bundle, prep_id, root)
            if problem:
                return {"ok": False,
                        "errors": [problem + "；没有改动已有文件，请检查执行包。"]}
            return {"ok": True, "run": _run_row(root, bundle, run), "recovered": True}
        from evolve.cli.arms import _prep_session
        args = SimpleNamespace(spec=str(bundle / "experiment.yaml"), state=str(state_path),
                               root=str(root))
        try:
            rebuilt = _prep_session(args, session, str(recorded["started_at"]))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return {"ok": False,
                    "errors": [f"运行登记无法从已有状态重建：{exc}；没有覆盖状态文件。"]}
        if not rebuilt:
            return {"ok": False, "errors": ["已有状态不能生成实验运行登记；没有覆盖状态文件。"]}
        atomic_write_text(run_path, json.dumps(rebuilt, ensure_ascii=False, indent=2) + "\n")
        return {"ok": True, "run": _run_row(root, bundle, rebuilt), "recovered": True,
                "rebuiltRegistration": True}


def action_run_start(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    prep_id = str(payload.get("prepId") or "")
    mode = str(payload.get("mode") or "manual")
    approvals = payload.get("approvals") or []
    if not NAME_RE.match(prep_id) or mode not in ("manual", "assisted"):
        return {"ok": False, "errors": ["实验标识或执行方式不合法"]}
    if (not isinstance(approvals, list) or any(
            item not in ("evaluate", "reflect", "merge", "optimize") for item in approvals)):
        return {"ok": False, "errors": ["审批动作不受支持"]}
    bundle = _prep_root(base) / prep_id
    if not bundle.is_dir() or not (bundle / "experiment.yaml").is_file():
        return {"ok": False, "errors": ["没有找到可运行的探索实验执行包"]}
    if (bundle / "state.json").exists() or (bundle / "run.json").exists():
        return _existing_run_start(root, base, bundle, prep_id, payload)
    try:
        raw_spec = yaml.safe_load(read_text(bundle / "experiment.yaml"))
        spec = ExperimentSpec.from_dict(raw_spec)
        spec.validate()
    except Exception as exc:
        return {"ok": False, "errors": [f"实验配置无效，未建立运行：{exc}"]}
    manifest = _read_json(bundle / "manifest.json")
    if manifest is None:
        return {"ok": False, "errors": ["执行包缺少可读的 manifest.json，无法核对样本；请重新生成执行包。"]}
    sample_errors = _run_start_sample_errors(base, spec, manifest)
    if sample_errors:
        return {"ok": False, "errors": sample_errors}
    args = [sys.executable, str(Path(__file__).resolve().parent / "evolve.py"),
            "experiment", "arms", "init", "--spec", str(bundle / "experiment.yaml"),
            "--state", str(bundle / "state.json"), "--root", str(root),
            "--policy", str(bundle / "policy.yaml"), "--automation-mode", mode]
    for kind in dict.fromkeys(approvals if mode == "assisted" else []):
        args.extend(["--approve-kind", kind])
    for name, flag in (("maxSeconds", "--max-seconds"), ("targetScore", "--target-score")):
        if payload.get(name) not in (None, ""):
            args.extend([flag, str(payload[name])])
    try:
        completed = subprocess.run(args, cwd=root, capture_output=True, text=True,
                                   encoding="utf-8", timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "errors": [f"实验启动失败：{exc}"]}
    if completed.returncode:
        return {"ok": False, "errors": [completed.stderr.strip() or "实验初始化失败"]}
    run = _read_json(bundle / "run.json")
    if not run:
        return {"ok": False, "errors": ["实验状态已创建，但运行登记缺失，请检查执行包"]}
    return {"ok": True, "run": _run_row(base.parent.parent, bundle, run)}


def action_run_session_bind(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    """把已创建的 Agent 会话登记到实验运行，供面板显示会话状态。"""
    prep_id = str(payload.get("prepId") or "")
    agent_session_id = str(payload.get("agentSessionId") or "")
    if not NAME_RE.match(prep_id) or not AGENT_SESSION_RE.match(agent_session_id):
        return {"ok": False, "errors": ["运行标识或会话标识不合法"]}
    bundle = _prep_root(base) / prep_id
    run_path = bundle / "run.json"
    run = _read_json(run_path)
    if not run:
        return {"ok": False, "errors": ["没有找到已登记的实验运行"]}
    raw_state = str(run.get("state") or "")
    state_path = Path(raw_state) if raw_state else run_path
    if raw_state and not state_path.is_absolute():
        state_path = base.parent.parent / state_path
    with log_lock(Path(str(state_path) + ".lock")) as locked:
        if not locked:
            return {"ok": False, "errors": ["运行状态锁不可用"]}
        # 重新读取，避免覆盖执行端刚写入的心跳。
        run = _read_json(run_path) or run
        run["agent_session_id"] = agent_session_id
        run["agent_session_bound_at"] = datetime.now(timezone.utc).replace(
            microsecond=0).isoformat()
        atomic_write_text(run_path, json.dumps(run, ensure_ascii=False, indent=2) + "\n")
    return {"ok": True, "run": _run_row(base.parent.parent, bundle, run)}


def action_run_control(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    prep_id = str(payload.get("prepId") or "")
    command = str(payload.get("command") or "")
    if not NAME_RE.match(prep_id) or command not in ("pause", "resume", "approve", "stop"):
        return {"ok": False, "errors": ["运行标识或控制动作不合法"]}
    state_path = _candidate_state(root, base, prep_id)
    if state_path is None:
        return {"ok": False, "errors": ["没有找到该实验的运行状态"]}
    try:
        with log_lock(Path(str(state_path) + ".lock")) as locked:
            if not locked:
                raise ExperimentError("运行状态锁不可用")
            session = ExperimentSession.from_dict(json.loads(state_path.read_text(encoding="utf-8")))
            if command == "pause":
                if session.phase == "done":
                    raise ExperimentError("实验已经结束")
                session.paused = True
            elif command == "stop":
                session.stop()
            elif command == "resume":
                if session.stop_reason == "user_stop":
                    raise ExperimentError("已停止的实验不能恢复，请复用配置新建实验")
                session.paused = False
            else:
                session.approve(str(payload.get("actionKey") or ""))
            atomic_write_text(state_path, json.dumps(session.to_dict(), ensure_ascii=False, indent=2) + "\n")
            run_path = state_path.parent / "run.json"
            stored = _read_json(run_path)
            if stored is not None:
                stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
                stored["updated_at"] = stamp
                stored["last_heartbeat_at"] = stamp
                if command == "stop":
                    stored["stop_reason"] = session.stop_reason
                atomic_write_text(run_path, json.dumps(stored, ensure_ascii=False, indent=2) + "\n")
    except (OSError, ValueError, ExperimentError) as exc:
        return {"ok": False, "errors": [str(exc)]}
    return {"ok": True, "run": _run_row(base.parent.parent,
            state_path.parent, _read_json(state_path.parent / "run.json") or {"state": str(state_path)})}


# ---------------------------------------------------------------- 验证实验桥

def _candidate_state(root: Path, base: Path, experiment_id: str) -> Optional[Path]:
    """找搜索记录的 state：优先 run.json 的 state，退到 prep 目录里的 *state.json。"""
    bundle = base / "workspace" / "prep" / experiment_id
    if not bundle.is_dir():
        return None
    run = _read_json(bundle / "run.json") or {}
    paths: List[Path] = []
    raw = str(run.get("state") or "").strip()
    if raw:
        path = Path(raw)
        paths.append(path if path.is_absolute() else root / path)
    paths.extend(sorted(bundle.glob("*state.json")))
    paths.append(bundle / "state.json")
    seen: set = set()
    for path in paths:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        try:
            resolved.relative_to(root.resolve())
        except ValueError:
            continue
        if path.is_file():
            return path
    return None


def _candidate_text(node: Any, candidate_id: str, depth: int = 0) -> Optional[str]:
    """在 loop 自己的 state 结构里找候选正文；只认 text / new_text / best_skill。"""
    if depth > 10:
        return None
    if isinstance(node, dict):
        ids = {str(node.get("id") or ""), str(node.get("candidate_id") or "")}
        if candidate_id in ids:
            for key in ("text", "new_text", "best_skill"):
                value = node.get(key)
                if isinstance(value, str) and value.strip():
                    return value
        for value in node.values():
            found = _candidate_text(value, candidate_id, depth + 1)
            if found is not None:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _candidate_text(item, candidate_id, depth + 1)
            if found is not None:
                return found
    return None


def _candidate_scope(state: Dict[str, Any], arm: str) -> Any:
    if not arm:
        return state
    scopes = [item for item in state.get("arm_results", [])
              if isinstance(item, dict) and item.get("arm") == arm]
    arms = (state.get("spec") or {}).get("arms") or []
    index = state.get("arm_index")
    if isinstance(index, int) and 0 <= index < len(arms) and arms[index].get("name") == arm:
        scopes.append(state.get("loop") or {})
    return scopes


def _candidate_texts(node: Any, candidate_id: str, depth: int = 0) -> set:
    if depth > 10:
        return set()
    found = set()
    if isinstance(node, dict):
        if node.get("best_id") == candidate_id and isinstance(node.get("best_skill"), str) and node["best_skill"].strip():
            found.add(node["best_skill"])
        if candidate_id in (node.get("id"), node.get("candidate_id")):
            for key in ("text", "new_text", "best_skill", "skill"):
                value = node.get(key)
                if isinstance(value, str) and value.strip():
                    found.add(value)
                    break
        for value in node.values():
            found.update(_candidate_texts(value, candidate_id, depth + 1))
    elif isinstance(node, list):
        for value in node:
            found.update(_candidate_texts(value, candidate_id, depth + 1))
    return found


def _text_kind(text: str, file_chars: Optional[int]) -> Tuple[str, str]:
    """区分完整替换文本与搜索短提示；只做提示，最终仍由用户确认。"""
    size = len(text or "")
    if not file_chars:
        return "unknown", "读不到来源文件长度，无法判断是否完整替换文本"
    if size >= max(500, int(file_chars * 0.5)):
        return "full", "长度接近来源文件，像完整替换文本"
    if size < 200 or size < file_chars * 0.2:
        return "hint", "长度远小于来源文件，像搜索提示而不是完整替换文本"
    return "unknown", "长度介于两者之间，无法自动判断；请确认是否完整替换文本"


def _target_file(target: str, component: str) -> str:
    """由 region 推出可修改文件；推不出就留空，让调用方标缺失。"""
    region = resolve_region(component)
    if region is None:
        return ""
    if target == "skill" and region.skill not in ("knowledge", "harness", "tooling"):
        return f"skills/{region.skill}/SKILL.md"
    paths = [str(item).rstrip("/") for item in region.paths]
    if len(paths) == 1 and Path(paths[0]).suffix:
        return paths[0]
    return ""


def _git_show(root: Path, revision: str, relative: str) -> Optional[str]:
    if not revision or not NAME_RE.match(revision):
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "show", f"{revision}:{relative}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def _git_files(root: Path, revision: str, prefix: str) -> List[str]:
    if not revision or not NAME_RE.match(revision):
        return []
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-tree", "-r", "--name-only",
             revision, "--", prefix],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _relative_scope_path(raw: Any, label: str = "路径") -> str:
    """把界面与 API 的路径输入收成仓库相对路径；拒绝绝对路径与上级目录。"""
    text = str(raw or "").replace("\\", "/").strip()
    if not text:
        return ""
    if "\x00" in text:
        raise PrepError("E_SCOPE", f"{label}包含无效的空字符；请填写仓库内的相对路径。")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise PrepError(
            "E_SCOPE", f"{label} {text} 是绝对路径；只接受仓库内的相对路径，"
            "不能使用盘符、前导斜杠或 UNC 路径。")
    if any(part == ".." for part in text.split("/")):
        raise PrepError(
            "E_SCOPE", f"{label} {text} 包含“..”路径分量；只接受仓库内的相对路径，"
            "不能跳出授权目录。")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts:
        raise PrepError("E_SCOPE", f"{label} {text} 不是可用的仓库内相对路径。")
    return "/".join(parts)


def _normalize_scope_entries(value: Any, label: str) -> List[str]:
    """把额外路径／排除路径收成去重后的仓库相对路径，顺序保持界面输入。"""
    items = [value] if isinstance(value, str) else (value if isinstance(value, list) else [])
    result: List[str] = []
    for item in items:
        if not str(item).strip():
            continue
        path = _relative_scope_path(item, label)
        if path not in result:
            result.append(path)
    return result


def _scope_path_excluded(name: str, exclude_items: List[str]) -> bool:
    return any(name == item or name.startswith(item.rstrip("/") + "/")
               for item in exclude_items)


def _scope_seed_files(root: Path, base_rev: str, regions: List[Any],
                      include: Any = None, exclude: Any = None) -> Dict[str, str]:
    """从固定 Git 基线读取所选范围的初始文件，不静默挑第一个文件。"""
    files: Dict[str, str] = {}
    include_items = [str(item).strip() for item in (include or []) if str(item).strip()]
    exclude_items = [_relative_scope_path(item, "排除路径") for item in (exclude or [])
                     if str(item).strip()]

    def names_for(path: str) -> List[str]:
        if not path:
            return []
        listed = _git_files(root, base_rev, path.rstrip("/"))
        if listed:
            return listed
        return [path] if "/" in path and _git_show(root, base_rev, path) is not None else []

    def allowed_by_scope(name: str) -> bool:
        for region in regions:
            try:
                target = get_target(region.target_kind)
            except ValueError:
                continue
            if target.artifact.allowed(name, region):
                return True
        return False

    def add(name: str) -> None:
        if name in files or _scope_path_excluded(name, exclude_items):
            return
        content = _git_show(root, base_rev, name)
        if content is None:
            return
        files[name] = content

    for region in regions:
        target = get_target(region.target_kind)
        prefixes = list(region.paths) or region_files(region)
        test_paths = list(region.test_paths or ())
        for prefix in prefixes:
            path = _relative_scope_path(prefix, "范围路径")
            for name in names_for(path):
                if not target.artifact.allowed(name, region):
                    continue
                if any(name == item or name.startswith(item.rstrip("/") + "/")
                       for item in test_paths):
                    continue
                add(name)
    for item in include_items:
        path = _relative_scope_path(item, "额外路径")
        names = names_for(path)
        if not names:
            raise PrepError(
                "E_SCOPE", f"额外路径 {item} 不存在于固定 Git 基线，"
                "或不是可读取的仓库文件；请检查拼写与仓库相对路径。")
        for name in names:
            if not allowed_by_scope(name):
                raise PrepError(
                    "E_SCOPE", f"额外路径 {name} 不在已选修改范围内，或不属于授权资产")
            add(name)
    if not files:
        raise PrepError("E_SEED", "所选范围在固定 Git 基线没有可读取的文件，无法建立初始版本")
    total = sum(len(text.encode("utf-8")) for text in files.values())
    if len(files) > SEED_FILES_LIMIT or total > SEED_FILES_BYTES_LIMIT:
        def size_label(value: int) -> str:
            if value < 1024:
                return f"{value} B"
            if value < 1024 * 1024:
                return f"{value / 1024:.1f}".rstrip("0").rstrip(".") + " KiB"
            return f"{value / (1024 * 1024):.2f}".rstrip("0").rstrip(".") + " MiB"

        raise PrepError(
            "E_SEED",
            f"所选范围会纳入 {len(files)} 个文件，共 {size_label(total)}（{total} 字节），"
            f"超过自动初始版本上限：最多 {SEED_FILES_LIMIT} 个文件、"
            f"{size_label(SEED_FILES_BYTES_LIMIT)}（{SEED_FILES_BYTES_LIMIT} 字节）。"
            "请取消部分可改方面或改选文件更少的范围，也可以在“高级设置”的"
            "“排除文件或目录”中填写要排除的文件或子目录后再试；"
            "“额外指定文件或目录”只会增加文件，不能缩小范围。")
    return files


def _snapshot_records(node: Any, candidate_id: str, depth: int = 0,
                      found: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    found = found if found is not None else []
    if depth > 10:
        return found
    if isinstance(node, dict):
        ids = {str(node.get("id") or ""), str(node.get("candidate_id") or "")}
        if candidate_id in ids:
            files = node.get("files")
            if not isinstance(files, dict) or any(
                    not isinstance(key, str) or not isinstance(value, str)
                    for key, value in files.items()):
                files = {}
            text = node.get("text")
            if text is None:
                for key in ("new_text", "best_skill", "skill"):
                    if isinstance(node.get(key), str) and node[key].strip():
                        text = node[key]
                        break
            text = str(text or "")
            if files or text.strip():
                found.append({
                    "id": candidate_id, "text": text, "files": dict(files),
                    "parent": node.get("parent"),
                    "target": str(node.get("target") or ""),
                    "component": str(node.get("component") or ""),
                })
                return found
        if (node.get("best_id") == candidate_id
                and isinstance(node.get("best_skill"), str) and node["best_skill"].strip()):
            found.append({
                "id": candidate_id, "text": node["best_skill"], "files": {},
                "parent": node.get("parent"),
                "target": str(node.get("target") or ""),
                "component": str(node.get("component") or ""),
            })
            return found
        for value in node.values():
            _snapshot_records(value, candidate_id, depth + 1, found)
    elif isinstance(node, list):
        for value in node:
            _snapshot_records(value, candidate_id, depth + 1, found)
    return found


def _unique_snapshots(scope: Any, candidate_id: str) -> List[Dict[str, Any]]:
    unique: Dict[Any, Dict[str, Any]] = {}
    for item in _snapshot_records(scope, candidate_id):
        key = (item.get("text") or "",
               tuple(sorted((item.get("files") or {}).items())),
               str(item.get("parent") or ""))
        unique.setdefault(key, item)
    return list(unique.values())


def _parent_id(snapshot: Dict[str, Any]) -> str:
    parent = snapshot.get("parent")
    if isinstance(parent, list):
        return str(parent[0]) if parent else ""
    return str(parent or "")


def _initial_snapshot(scope: Any, snapshot: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    current = snapshot
    visited = set()
    while current:
        if str(current.get("id") or "") == "seed":
            return current
        parent = _parent_id(current)
        if not parent or parent in visited:
            return None
        visited.add(parent)
        found = _unique_snapshots(scope, parent)
        if len(found) != 1:
            return None
        current = found[0]
    return None


def _snapshot_file_map(snapshot: Optional[Dict[str, Any]], file_hint: str) -> Dict[str, str]:
    if not isinstance(snapshot, dict):
        return {}
    files = snapshot.get("files")
    if isinstance(files, dict) and files:
        return {str(path): str(text) for path, text in files.items()}
    text = snapshot.get("text")
    if isinstance(text, str) and text:
        return {file_hint or "候选正文": text}
    return {}


def _snapshot_comparison(before: Optional[Dict[str, Any]], after: Dict[str, Any],
                         file_hint: str) -> Dict[str, Any]:
    if before is None:
        return {"available": False, "reason": "父候选或初始版本未记录", "files": [],
                "fileCount": 0, "added": 0, "deleted": 0}
    before_files = _snapshot_file_map(before, file_hint)
    after_files = _snapshot_file_map(after, file_hint)
    paths = sorted(set(before_files) | set(after_files))
    rows: List[Dict[str, Any]] = []
    for path in paths:
        old = before_files.get(path, "")
        new = after_files.get(path, "")
        if old == new:
            continue
        status = "added" if not old and new else "deleted" if old and not new else "modified"
        fromfile = "/dev/null" if status == "added" else "a/" + path
        tofile = "/dev/null" if status == "deleted" else "b/" + path
        lines = list(difflib.unified_diff(
            old.splitlines(), new.splitlines(), fromfile=fromfile, tofile=tofile,
            lineterm=""))
        diff = "diff --git a/" + path + " b/" + path + "\n" + "\n".join(lines)
        added = sum(1 for line in lines if line.startswith("+") and not line.startswith("+++"))
        deleted = sum(1 for line in lines if line.startswith("-") and not line.startswith("---"))
        rows.append({"path": path, "status": status, "added": added, "deleted": deleted,
                     "diff": diff})
    return {
        "available": True, "files": rows, "fileCount": len(rows),
        "added": sum(item["added"] for item in rows),
        "deleted": sum(item["deleted"] for item in rows),
        "basis": "files" if after.get("files") else "candidate-text",
    }


def action_candidate_read(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    experiment_id = str(payload.get("experimentId") or "").strip()
    candidate_id = str(payload.get("candidateId") or "").strip()
    target = str(payload.get("target") or "").strip()
    component = str(payload.get("component") or "").strip()
    source_revision = str(payload.get("sourceRevision") or "").strip()
    expected = str(payload.get("textDigest") or "").strip()
    if not NAME_RE.match(experiment_id):
        return {"ok": False, "reason": "invalid_experiment_id",
                "errors": ["实验 id 不合法"]}
    if not candidate_id or len(candidate_id) > 64:
        return {"ok": False, "reason": "invalid_candidate_id",
                "errors": ["候选 id 不合法"]}
    source = None
    metadata = {}
    run_id = str(payload.get("runId") or "").strip()
    if run_id:
        from evolve.store import open_store
        from evolve.proposal_engine import bind_candidate_source
        try:
            source = bind_candidate_source(open_store(base), {
                "experiment_id": experiment_id, "run_id": run_id, "candidate_id": candidate_id,
                "text_digest": expected, "search_event_id": payload.get("searchEventId")})
            match = open_store(base).get_search_candidate(experiment_id, run_id, candidate_id, source["search_event_id"])
        except ValueError as exc:
            return {"ok": False, "errors": [str(exc)], "reason": "source_mismatch"}
        item, search = match["candidate"], match["search"]
        if payload.get("arm") and payload["arm"] != item.get("arm"):
            return {"ok": False, "errors": ["候选 arm 与搜索记录不一致"], "reason": "source_mismatch"}
        payload = dict(payload, arm=item.get("arm") or "")
        target, component = search.get("target") or "", search.get("component") or ""
        source_revision, expected = search.get("source_revision") or "", source["text_digest"]
        arm_record = next((r for r in search.get("rounds", []) if r.get("run_id") == run_id), {})
        algorithm = ({"id": arm_record.get("loop"), "version": arm_record.get("algorithm_version")}
                     if arm_record else search.get("algorithm") or {})
        spec_snapshot = search.get("spec_snapshot") if isinstance(search.get("spec_snapshot"), dict) else {}
        search_scope = (spec_snapshot.get("scope_regions") or search.get("scope_regions")
                        or ([search.get("component")] if search.get("component") else []))
        metadata = {"source": source, "algorithm": algorithm, "searchScore": item.get("mean_score"),
                    "searchScores": item.get("scores") or {},
                    "scopeRegions": list(search_scope) if isinstance(search_scope, list) else [],
                    "baseRev": spec_snapshot.get("base_rev") or search.get("source_revision") or ""}
    state_path = _candidate_state(root, base, experiment_id)
    if state_path is None:
        return {"ok": False, "reason": "state_missing",
                "errors": ["没有找到这次搜索的 state，无法读取候选正文；请粘贴候选正文。"],
                "statePath": ""}
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"ok": False, "reason": "state_unreadable",
                "errors": [f"state 读不出：{exc}"], "statePath": rel_path(root, state_path)}
    if not metadata.get("scopeRegions") and isinstance(state, dict):
        state_spec = state.get("spec") if isinstance(state.get("spec"), dict) else {}
        state_scope = state_spec.get("scope_regions") or []
        if isinstance(state_scope, list) and state_scope:
            metadata["scopeRegions"] = [str(item) for item in state_scope]
    arm = str(payload.get("arm") or "")
    scope = _candidate_scope(state, arm)
    snapshots = _unique_snapshots(scope, candidate_id)
    if len(snapshots) > 1:
        return {"ok": False, "reason": "ambiguous_candidate",
                "errors": ["存在同名但内容不同的候选，请明确选择来源 arm"]}
    snapshot = snapshots[0] if snapshots else None
    if snapshot is None and candidate_id == "seed" and not arm:
        raw_seed = state.get("arm_seed_text") if isinstance(state, dict) else None
        if isinstance(raw_seed, str) and raw_seed.strip():
            snapshot = {"id": "seed", "text": raw_seed, "files": {},
                        "parent": None, "target": target, "component": component}
    if snapshot is None:
        return {"ok": False, "reason": "candidate_text_missing",
                "errors": ["state 里没有这条候选的内容；请从工作区/Agent 取，或手工粘贴。"],
                "statePath": rel_path(root, state_path)}
    text = str(snapshot.get("text") or "")
    files = snapshot.get("files") if isinstance(snapshot.get("files"), dict) else {}
    if not text and not files:
        return {"ok": False, "reason": "candidate_text_missing",
                "errors": ["state 里没有这条候选的内容；请从工作区/Agent 取，或手工粘贴。"],
                "statePath": rel_path(root, state_path)}
    digest = content_digest(files, text)
    digest_match = not expected or digest == expected
    file = _target_file(target, component)
    old = _git_show(root, source_revision, file) if file else None
    if files:
        kind, kind_reason = "files", "候选由完整文件版本组成"
    else:
        kind, kind_reason = _text_kind(text, len(old) if old is not None else None)
    parent_id = _parent_id(snapshot)
    parent_snapshot = None
    parent_reason = "父候选未记录"
    if parent_id:
        parent_found = _unique_snapshots(scope, parent_id)
        if len(parent_found) == 1:
            parent_snapshot = parent_found[0]
        else:
            parent_reason = "父候选无法唯一定位" if parent_found else "父候选不在候选记录中"
    initial = _initial_snapshot(scope, snapshot)
    file_hint = file or (next(iter(sorted(files))) if len(files) == 1 else "候选正文")
    def comparison(before, reason):
        if before is None:
            return {"available": False, "reason": reason, "files": [],
                    "fileCount": 0, "added": 0, "deleted": 0}
        return _snapshot_comparison(before, snapshot, file_hint)
    parent_diff = comparison(parent_snapshot, parent_reason)
    initial_diff = comparison(initial, "初始版本未记录")
    parent_diff["candidateId"] = parent_id if parent_snapshot else None
    initial_diff["candidateId"] = initial.get("id") if initial else None
    basis = "files" if files else "candidate-text"
    return {
        "ok": digest_match,
        "reason": "" if digest_match else "digest_mismatch",
        "errors": [] if digest_match else [
            "候选正文摘要与记录不一致：请确认复制的是这条候选的完整正文，不是摘要或 diff。"],
        "text": text,
        "textDigest": digest,
        "textKind": kind,
        "textKindReason": kind_reason,
        "textLength": len(text),
        "content": {"text": text, "files": dict(files)},
        "snapshot": {
            "id": candidate_id,
            "parentIds": [parent_id] if parent_id else [],
            "files": sorted(files),
        },
        "diffs": {
            "basis": basis,
            "label": "文件差异" if basis == "files" else "候选文本差异",
            "parent": parent_diff,
            "initial": initial_diff,
        },
        "digestMatch": digest_match,
        "statePath": rel_path(root, state_path),
        "file": file,
        "fileChars": len(old) if old is not None else None,
        "sourceRevision": source_revision,
        "target": target,
        "component": component,
        "candidateId": candidate_id,
        "arm": arm,
        "scopeRegions": metadata.get("scopeRegions") or ([component] if component else []),
        **metadata,
        "linkedProposals": _candidate_proposals(base, source) if source else [],
    }


def _candidate_proposals(base, source):
    if not source:
        return []
    unique = {}
    for row, proposal in _proposal_rows(base):
        origin = proposal.get("source") or {}
        keys = ("experiment_id", "run_id", "candidate_id", "text_digest", "search_event_id")
        if all(origin.get(key) == source.get(key) for key in keys):
            unique[proposal["id"]] = {"id": proposal["id"], "summary": proposal.get("summary") or proposal["id"]}
    return list(unique.values())


def action_candidate_proposal(root, base, payload):
    candidate = action_candidate_read(root, base, payload)
    if not candidate.get("ok"):
        return candidate
    if not candidate.get("source"):
        return {"ok": False, "errors": ["请明确选择已记录的搜索 run 与原始候选，不能只按候选名生成提案"]}
    source_key = sha256_text(json.dumps(candidate["source"], sort_keys=True, ensure_ascii=False))[:12]
    return action_proposal_task(root, base, {
        "name": str(payload.get("name") or "").strip() or "Candidate " + candidate["candidateId"] + " " + source_key,
        "requirement": "根据原始搜索候选确定修改方案，生成实际仓库修改，并完成必要检查。保留无关的现有行为；候选与当前代码冲突时说明冲突，不自行扩大修改范围。搜索评分不能替代正式验证。"
        + (("\n用户补充要求：\n" + str(payload["requirement"]).strip()) if str(payload.get("requirement") or "").strip() else ""),
        "target": candidate["target"], "component": candidate["component"],
        "scopeRegions": candidate.get("scopeRegions") or [],
        "source": candidate["source"],
        "proposalId": payload.get("proposalId") or "",
    })


def action_proposal_candidate(root, base, payload):
    from evolve.store import open_store
    from evolve.proposal_engine import bind_candidate_source
    try:
        row, proposal = _proposal_for_validation(base, payload)
        origin = proposal.get("source") or {}
        if not any(origin.get(k) for k in ("experiment_id", "run_id", "candidate_id")):
            return {"ok": True, "source": None, "note": "此提案没有搜索 Candidate 来源"}
        source = bind_candidate_source(open_store(base), origin, proposal.get("target"), proposal.get("component"), require_digest=True)
        result = action_candidate_read(root, base, _candidate_query(source))
        match = open_store(base).get_search_candidate(source["experiment_id"], source["run_id"], source["candidate_id"], source["search_event_id"])
        item, search = match["candidate"], match["search"]
        arm = next((r for r in search.get("rounds", []) if r.get("run_id") == source["run_id"]), {})
        return {"ok": True, "source": source,
                "text": result.get("text") if result.get("ok") else None,
                "content": result.get("content"), "diffs": result.get("diffs"),
                "snapshot": result.get("snapshot"),
                "warning": "；".join(result.get("errors") or []),
                "algorithm": ({"id": arm.get("loop"), "version": arm.get("algorithm_version")} if arm else search.get("algorithm") or {}),
                "searchScore": item.get("mean_score"), "searchScores": item.get("scores") or {},
                "linkedProposals": _candidate_proposals(base, source)}
    except (ValueError, OSError) as exc:
        return {"ok": False, "errors": [str(exc)]}


def _candidate_query(source):
    return {"experimentId": source["experiment_id"], "runId": source["run_id"],
            "candidateId": source["candidate_id"], "textDigest": source["text_digest"],
            "searchEventId": source.get("search_event_id")}


def action_candidate_fork(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    candidate = action_candidate_read(root, base, payload)
    if not candidate.get("ok"):
        return candidate
    if candidate.get("source"):
        payload = dict(payload, target=candidate["target"], component=candidate["component"],
                       textDigest=candidate["textDigest"])
    if not payload.get("textDigest"):
        return {"ok": False, "errors": ["缺少记录的候选摘要，无法验证版本"]}
    if resolve_region(payload.get("component")) is None or resolve_region(payload["component"]).target_kind != payload.get("target"):
        return {"ok": False, "errors": ["候选目标与区域不匹配"]}
    parent = {key: payload.get(key) for key in
              ("experimentId", "runId", "searchEventId", "candidateId", "arm", "target", "component", "sourceRevision")}
    parent["textDigest"] = candidate["textDigest"]
    return {"ok": True, "draftPatch": {
        "experimentName": "", "target": payload["target"], "component": payload["component"],
        "seed": {"kind": "inline", "text": candidate["text"]},
        "parentCandidate": parent,
    }}


def _shell_arg(value):
    text = str(value)
    return "'" + text.replace("'", "''") + "'" if sys.platform.startswith("win") else shlex.quote(text)


def _validation_command(root: Path, proposal: Path, validation: Dict[str, Any],
                        output: Path) -> str:
    samples = []
    for item in validation.get("samples") or []:
        path = Path(str(item))
        samples.append(str(path if path.is_absolute() else root / path))
    args = [
        ("& " if sys.platform.startswith("win") else "") + _shell_arg(sys.executable), _shell_arg(Path(__file__).with_name("evolve.py")), "experiment", "flow",
        "--root", _shell_arg(root), "--proposal", _shell_arg(proposal),
        "--samples", *[_shell_arg(item) for item in samples],
        "--output", _shell_arg(output),
    ]
    for key, flag in (("judge", "--judge"), ("policy", "--policy")):
        value = str(validation.get(key) or (output / "judge.json" if key == "judge" else "")).strip()
        if value:
            args.extend([flag, _shell_arg(value)])
    proposal_id = str(validation.get("proposalId") or "").strip()
    if proposal_id:
        # 复用已有提案编号：验证结果才能挂回提案详情的版本树。
        args.extend(["--proposal-id", _shell_arg(proposal_id)])
    runner = str(validation.get("runner") or "").strip()
    if runner:
        args.extend(["--runner-command", _shell_arg(runner)])
    for key, flag in (("sourceExperimentId", "--source-experiment-id"),
                      ("sourceRunId", "--source-run-id"),
                      ("sourceCandidateId", "--source-candidate-id")):
        value = str(validation.get(key) or "").strip()
        if value:
            args.extend([flag, _shell_arg(value)])
    if validation.get("configPath"):
        args.extend(["--validation-config", _shell_arg(validation["configPath"])])
    return " ".join(args)


def action_validation_save(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    target = str(payload.get("target") or "").strip()
    component = str(payload.get("component") or "").strip()
    candidate_text = str(payload.get("candidateText") or "")
    candidate_id = str(payload.get("candidateId") or "candidate").strip()
    source_revision = str(payload.get("sourceRevision") or "").strip()
    summary = str(payload.get("summary") or "").strip()
    expected = str(payload.get("expected") or "").strip()
    risk = str(payload.get("risk") or "").strip()
    rollback = str(payload.get("rollback") or "").strip()
    if target not in TARGETS:
        return {"ok": False, "errors": [f"未知 target {target!r}"]}
    region = resolve_region(component)
    if region is None:
        return {"ok": False, "errors": [f"未知区域 {component!r}"]}
    if region.target_kind != target:
        return {"ok": False, "errors": [f"区域 {component} 不属于 target {target}"]}
    if not candidate_text.strip():
        return {"ok": False, "errors": ["候选正文为空"]}
    expected_digest = str(payload.get("textDigest") or "").strip()
    if expected_digest and sha256_text(candidate_text) != expected_digest:
        return {"ok": False, "reason": "digest_mismatch", "errors": [
            "候选正文摘要与记录不一致：不能生成 proposal。"]}
    if not summary or not expected or not risk or not rollback:
        return {"ok": False, "errors": ["summary / expected / risk / rollback 都必须填写"]}
    file = _target_file(target, component)
    if not file:
        return {"ok": False, "errors": ["这个区域推不出目标文件；请手工选择或改用区域。"]}
    old_text = _git_show(root, source_revision, file)
    if old_text is None:
        return {"ok": False, "errors": [
            f"读不到 {source_revision} 版本的 {file}；不能自动填 old_text，请先确认来源提交。"]}
    kind, kind_reason = _text_kind(candidate_text, len(old_text))
    if kind == "hint":
        return {"ok": False, "reason": "candidate_text_not_full",
                "textKind": kind, "textKindReason": kind_reason,
                "errors": ["候选正文是搜索短提示，不是完整替换文本；"
                           "先用 Agent 扩写为完整 new_text，再生成 proposal。"]}
    if not payload.get("confirmFull"):
        return {"ok": False, "reason": "confirmation_required",
                "textKind": kind, "textKindReason": kind_reason,
                "errors": ["请确认这段候选正文是完整替换文本。"]}
    candidate = {
        "candidate_id": candidate_id,
        "target_kind": target,
        "target_component": component,
        "region": component,
        "skill": region.skill,
        "file": file,
        "action": "modify",
        "old_text": old_text,
        "new_text": candidate_text,
        "base_rev": source_revision,
        "checks": [],
    }
    draft = {
        "target_kind": target,
        "target_component": component,
        "summary": summary,
        "expected": expected,
        "risk": risk,
        "rollback": rollback,
        "candidate": candidate,
    }
    try:
        validate_draft(draft)
    except Exception as exc:
        return {"ok": False, "errors": [f"proposal 校验失败：{exc}"]}
    validation: Dict[str, Any] = {
        "samples": [str(item) for item in payload.get("samples") or [] if str(item).strip()],
        "judge": str(payload.get("judge") or "").strip(),
        "runner": str(payload.get("runner") or "").strip(),
        "policy": str(payload.get("policy") or "").strip(),
        "sourceExperimentId": str(payload.get("experimentId") or experiment_id_from_spec(root, base, payload)),
        "sourceRunId": str(payload.get("runId") or "").strip(),
        "sourceCandidateId": candidate_id,
        "sourceArm": str(payload.get("arm") or ""),
    }
    if not validation["samples"]:
        return {"ok": False, "errors": ["至少选择一条验证样本"]}
    name = _safe_id(str(payload.get("id") or summary), draft)
    bundle = base / "workspace" / "validation" / name
    if bundle.exists() and any(bundle.iterdir()) and not payload.get("overwrite"):
        return {"ok": False, "exists": True,
                "errors": [f"验证实验 {name} 已存在；改名，或勾选覆盖同名验证实验。"]}
    bundle.mkdir(parents=True, exist_ok=True)
    raw_output = str(payload.get("output") or "").strip()
    if raw_output:
        output = Path(raw_output).expanduser()
        if not output.is_absolute():
            output = root / output
    else:
        output = bundle / "flow"
    if output.exists():
        return {"ok": False, "errors": [f"验证输出目录已存在：{output}"]}
    validation["output"] = str(output)
    proposal_path = bundle / "proposal.json"
    validation_path = bundle / "validation.json"
    task_path = bundle / "AGENT-TASK.md"
    atomic_write_text(proposal_path, json.dumps(draft, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(validation_path, json.dumps(
        {"schema": VALIDATION_SCHEMA, "id": name, **validation},
        ensure_ascii=False, indent=2) + "\n")
    command = _validation_command(root, proposal_path, validation, output)
    instruction = "\n".join([
        f"# 验证实验：{name}", "",
        "由你（Agent）执行下面的验证实验；不要要求用户手动跑 runner 或回写 judge。",
        "先用 --dry-run 检查 proposal 与样本，再正式跑；结果写回 RSIStore。", "",
        "```bash", command, "```", "",
        "边界：只接受 purpose=evaluation 的 active 样本；test/holdout 与 core regression 不进入验证。",
        "judge 必须有 meta.agent，并给每条样本 baseline/candidate 的 0/1。",
    ])
    atomic_write_text(task_path, instruction)
    return {
        "ok": True, "schema": VALIDATION_SCHEMA, "id": name,
        "dir": rel_path(root, bundle), "absolute": str(bundle),
        "files": {
            "proposal": rel_path(root, proposal_path),
            "validation": rel_path(root, validation_path),
            "task": rel_path(root, task_path),
        },
        "command": command, "instruction": instruction, "output": str(output),
    }


def _validation_bundle(base: Path, name: str) -> Path:
    return base / "workspace" / "validation" / name


def _validation_task_text(root: Path, bundle: Path, hint: Dict[str, Any]) -> str:
    return "\n".join([
        "# 扩写候选为完整 proposal", "",
        "由你（Agent）把下面的搜索短提示扩写成完整替换文本；不要把它当补丁直接应用。",
        "", "```text", str(hint.get("text") or ""), "```", "",
        f"- 实验：{hint.get('experimentId') or ''}",
        f"- run：{hint.get('runId') or ''}",
        f"- candidate：{hint.get('candidateId') or ''}",
        f"- 目标文件：{hint.get('file') or ''}",
        f"- 来源提交：{hint.get('sourceRevision') or ''}",
        f"- 原候选摘要：{hint.get('textDigest') or ''}", "",
        "步骤：",
        f"1. 读 `{hint.get('file') or ''}` 在来源提交下的原文，作为 candidate.old_text。",
        "2. 把短提示扩写成完整 candidate.new_text（不是摘要、不是 diff）。",
        "3. 写 `proposal.json` 到 " + str(bundle / "proposal.json") + "，",
        "   结构按 ProposalEngine.add：target_kind、target_component、summary、expected、risk、rollback、candidate。",
        "4. candidate 必须写 candidate_id、region、skill、file、action、old_text、new_text、base_rev。",
        "5. 不要改任何仓库文件；写完后回到页面点「读取 proposal」。", "",
        "边界：扩写后的候选是新候选，不能沿用原 text_digest；页面会把它记成 derived_from_hint。",
    ])


def action_validation_task(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    experiment_id = str(payload.get("experimentId") or "").strip()
    candidate_id = str(payload.get("candidateId") or "").strip()
    text = str(payload.get("text") or "")
    target = str(payload.get("target") or "").strip()
    component = str(payload.get("component") or "").strip()
    source_revision = str(payload.get("sourceRevision") or "").strip()
    if not text.strip():
        return {"ok": False, "errors": ["短提示为空"]}
    if target not in TARGETS or resolve_region(component) is None:
        return {"ok": False, "errors": ["target/component 不合法"]}
    file = _target_file(target, component)
    if not file:
        return {"ok": False, "errors": ["这个区域推不出目标文件"]}
    old = _git_show(root, source_revision, file)
    if old is None:
        return {"ok": False, "errors": [
            f"读不到 {source_revision} 版本的 {file}；先确认来源提交。"]}
    name = _safe_id(str(payload.get("id") or "hint-" + candidate_id), payload)
    bundle = _validation_bundle(base, name)
    if bundle.exists() and any(bundle.iterdir()) and not payload.get("overwrite"):
        return {"ok": False, "exists": True,
                "errors": [f"验证实验 {name} 已存在；改名，或勾选覆盖同名验证实验。"]}
    bundle.mkdir(parents=True, exist_ok=True)
    hint = {
        "schema": VALIDATION_SCHEMA, "id": name,
        "experimentId": experiment_id, "runId": str(payload.get("runId") or ""),
        "candidateId": candidate_id, "text": text,
        "arm": str(payload.get("arm") or ""),
        "textDigest": str(payload.get("textDigest") or ""),
        "target": target, "component": component,
        "sourceRevision": source_revision, "file": file,
        "samples": [str(item) for item in payload.get("samples") or [] if str(item).strip()],
        "output": str(payload.get("output") or ""),
        "judge": str(payload.get("judge") or ""),
        "runner": str(payload.get("runner") or ""),
        "policy": str(payload.get("policy") or ""),
        "createdAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    atomic_write_text(bundle / "hint.json",
                      json.dumps(hint, ensure_ascii=False, indent=2) + "\n")
    task = _validation_task_text(root, bundle, hint)
    atomic_write_text(bundle / "AGENT-TASK.md", task)
    return {
        "ok": True, "schema": VALIDATION_SCHEMA, "id": name,
        "dir": rel_path(root, bundle), "absolute": str(bundle),
        "files": {"hint": rel_path(root, bundle / "hint.json"),
                  "proposal": rel_path(root, bundle / "proposal.json"),
                  "task": rel_path(root, bundle / "AGENT-TASK.md")},
        "instruction": task,
        "proposalPath": str(bundle / "proposal.json"),
    }


def dict_of_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def action_validation_read(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    name = str(payload.get("id") or "").strip()
    if not NAME_RE.match(name):
        return {"ok": False, "errors": ["验证实验 id 不合法"]}
    bundle = _validation_bundle(base, name)
    proposal = _read_json(bundle / "proposal.json")
    if proposal is None:
        return {"ok": False, "errors": ["还没有 proposal.json；先让 Agent 写入。"]}
    try:
        validate_draft(proposal)
    except Exception as exc:
        return {"ok": False, "errors": [f"proposal 校验失败：{exc}"]}
    hint = _read_json(bundle / "hint.json") or {}
    return {
        "ok": True, "schema": VALIDATION_SCHEMA, "id": name,
        "dir": rel_path(root, bundle), "proposal": proposal,
        "candidate": dict_of_dict(proposal.get("candidate")),
        "hint": hint,
    }


JUDGE_PREVIEW_LIMIT = 200_000


def action_judge_preview(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    """按事件里记录的位置预览判定文件；校验目录、大小与摘要，不执行、不扫描。"""
    event_id = str(payload.get("eventId") or "").strip()
    if not NAME_RE.match(event_id):
        return {"ok": False, "reason": "bad_event", "errors": ["实验事件 id 不合法"]}
    from evolve.store import open_store
    rows = open_store(base).read()
    row = next((item for item in rows
                if item.get("kind") == "experiment"
                and str(item.get("event_id") or "") == event_id), None)
    if row is None:
        return {"ok": False, "reason": "not_found", "errors": ["找不到实验事件"]}
    data = dict_of_dict(row.get("data"))
    experiment = dict_of_dict(data.get("experiment"))
    validation = dict_of_dict(experiment.get("validation"))
    validation_input = dict_of_dict(validation.get("input"))
    expected = str(experiment.get("judge_sha256") or "").strip()
    raw_location = str(validation_input.get("judge")
                       or experiment.get("judge_path") or "").strip()
    base_result = {
        "ok": True, "eventId": event_id, "expectedSha256": expected,
        "location": raw_location, "found": False, "readable": False,
        "status": "unlocated", "text": None, "truncated": False,
    }
    if not raw_location:
        return dict(base_result, reason="事件没有记录判定文件位置")
    try:
        path = inside(root, raw_location)
    except PrepError as exc:
        return dict(base_result, status="outside_root", reason=str(exc))
    if not path.is_file():
        return dict(base_result, status="missing",
                    path=rel_path(root, path), reason="判定文件不存在")
    try:
        size = path.stat().st_size
    except OSError as exc:
        return dict(base_result, status="unreadable", path=rel_path(root, path),
                    reason="读不到判定文件：" + str(exc))
    if size > JUDGE_PREVIEW_LIMIT:
        return dict(base_result, status="too_large", path=rel_path(root, path),
                    bytes=size, reason="判定文件超过预览上限")
    if not expected:
        return dict(base_result, status="digest_missing", path=rel_path(root, path),
                    bytes=size, reason="事件没有记录判定文件摘要，不能据此打开原文")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return dict(base_result, status="unreadable", path=rel_path(root, path),
                    reason="读不到判定文件：" + str(exc))
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected:
        return dict(base_result, status="digest_mismatch", path=rel_path(root, path),
                    bytes=len(raw), actualSha256=actual,
                    reason="判定文件摘要与实验记录不一致")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return dict(base_result, status="unreadable", path=rel_path(root, path),
                    bytes=len(raw), actualSha256=actual,
                    reason="判定文件不是 UTF-8：" + str(exc))
    return dict(base_result, found=True, readable=True, status="ok",
                path=rel_path(root, path), bytes=len(raw), actualSha256=actual,
                text=clip(text, TEXT_LIMIT), truncated=len(text) > TEXT_LIMIT,
                reason="")


def action_validation_finalize(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    name = str(payload.get("id") or "").strip()
    if not NAME_RE.match(name):
        return {"ok": False, "errors": ["验证实验 id 不合法"]}
    bundle = _validation_bundle(base, name)
    proposal = _read_json(bundle / "proposal.json")
    if proposal is None:
        return {"ok": False, "errors": ["还没有 proposal.json；先让 Agent 写入。"]}
    try:
        validate_draft(proposal)
    except Exception as exc:
        return {"ok": False, "errors": [f"proposal 校验失败：{exc}"]}
    hint = _read_json(bundle / "hint.json") or {}
    samples = [str(item) for item in (payload.get("samples") or hint.get("samples") or [])
               if str(item).strip()]
    if not samples:
        return {"ok": False, "errors": ["至少选择一条验证样本"]}
    raw_output = str(payload.get("output") or hint.get("output") or "").strip()
    if raw_output:
        output = Path(raw_output).expanduser()
        if not output.is_absolute():
            output = root / output
    else:
        output = bundle / "flow"
    if output.exists():
        return {"ok": False, "errors": [f"验证输出目录已存在：{output}"]}
    validation = {
        "samples": samples,
        "judge": str(payload.get("judge") or hint.get("judge") or "").strip(),
        "runner": str(payload.get("runner") or hint.get("runner") or "").strip(),
        "policy": str(payload.get("policy") or hint.get("policy") or "").strip(),
        "sourceExperimentId": str(payload.get("experimentId") or hint.get("experimentId") or ""),
        "sourceRunId": str(payload.get("runId") or hint.get("runId") or ""),
        "sourceCandidateId": str(payload.get("candidateId") or hint.get("candidateId") or ""),
        "sourceArm": str(payload.get("arm") or hint.get("arm") or ""),
        "output": str(output),
        "derivedFromHint": {
            "textDigest": str(hint.get("textDigest") or ""),
            "text": str(hint.get("text") or ""),
            "statePath": "",
        },
    }
    validation_path = bundle / "validation.json"
    task_path = bundle / "AGENT-TASK.md"
    atomic_write_text(validation_path, json.dumps(
        {"schema": VALIDATION_SCHEMA, "id": name, **validation},
        ensure_ascii=False, indent=2) + "\n")
    command = _validation_command(root, bundle / "proposal.json", validation, output)
    instruction = "\n".join([
        f"# 验证实验：{name}", "",
        "由你（Agent）执行下面的验证实验；不要要求用户手动跑 runner 或回写 judge。",
        "先用 --dry-run 检查 proposal 与样本，再正式跑；结果写回 RSIStore。", "",
        "```bash", command, "```", "",
        "这是从搜索短提示扩写出的新候选，不是原搜索候选；验证对象是 proposal.json。",
        "边界：只接受 purpose=evaluation 的 active 样本；test/holdout 与 core regression 不进入验证。",
    ])
    atomic_write_text(task_path, instruction)
    return {
        "ok": True, "schema": VALIDATION_SCHEMA, "id": name,
        "dir": rel_path(root, bundle), "absolute": str(bundle),
        "files": {"proposal": rel_path(root, bundle / "proposal.json"),
                  "validation": rel_path(root, validation_path),
                  "task": rel_path(root, task_path)},
        "command": command, "instruction": instruction, "output": str(output),
    }


def experiment_id_from_spec(root: Path, base: Path, payload: Dict[str, Any]) -> str:
    """payload 里没给 experimentId 时，从 prep manifest 或 id 字段取。"""
    raw = str(payload.get("experimentId") or "").strip()
    if raw:
        return raw
    spec = base / "workspace" / "prep" / str(payload.get("id") or "")
    manifest = _read_json(spec / "manifest.json") or {}
    return str(manifest.get("id") or "")


# ---------------------------------------------------------------- 入口

def action_attribution_prepare(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    draft = {"target": payload.get("target"), "component": payload.get("component"),
             "attribution": payload.get("attribution")}
    result = workbench_attribution.binding(base, draft)
    if not result:
        raise PrepError("E_ATTRIBUTION", "请选择已保存的归因结果")
    region = next(item for item in result["regions"] if item["region"] == draft["component"])
    files = [item for item in action_seed_files(root, draft)["files"] if item["allowed"]]
    requested = str(payload.get("path") or "")
    path = requested or (files[0]["path"] if len(files) == 1 else "")
    if path and path not in {item["path"] for item in files}:
        raise PrepError("E_SEED_SCOPE", "文件不在所选区域的可用种子列表中")
    draft["goal"] = str(region.get("change") or result.get("summary") or region.get("description") or "")
    if path:
        seed = action_seed_slice(root, base, dict(draft, path=path))
        draft["seed"] = dict(seed, kind="file", path=path, sourceRevision=_git_head(root))
        draft["seed"].pop("ok", None)
    return {"ok": True, "draftPatch": draft, "files": files,
            "needsFileSelection": not bool(path),
            "notice": "已读取当前检出文件作为种子，可在种子步骤调整。" if path else "请在种子步骤选择该区域对应的文件。"}


def action_proposal_compare(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    from evolve.store import open_store
    from rsi_observatory import dict_of
    from evolve import proposal_delivery as delivery
    from evolve.proposal_engine import proposal_from_record, proposal_candidate
    from evolve.candidate import inspect_git_patch, git
    target = payload.get("target")
    refs = delivery.main_refs(root, base) if target else []
    legacy_targets = ("local-main", "remote-main", "upstream-main")
    if target == "baseline" or (target and (target in legacy_targets
                                            or any(ref["id"] == target for ref in refs))):
        row, record = _proposal_for_validation(base, dict(payload, proposalEventId=payload.get("eventA")))
        proposal = proposal_from_record(record)
        if target == "baseline":
            revision = proposal.artifact.get("base_rev")
            label = "Baseline（提案原始版本）"
        else:
            selected = next((r for r in refs if r["id"] == target), None)
            if not selected or not selected.get("sha"):
                return {"ok": False, "errors": ["所选 main 引用不存在；远端引用可先手动刷新"]}
            revision, label = selected["sha"], selected["label"]
        return dict(delivery.compare(root, proposal, revision), label=label,
                    refs=refs)
    ids = [str(payload.get(key) or "") for key in ("eventA", "eventB")]
    if any(not NAME_RE.fullmatch(key) for key in ids):
        raise PrepError("E_ARGS", "版本事件编号不合法")
    rows = open_store(base).read()
    selected = [next((row for row in rows if row.get("event_id") == key), None) for key in ids]
    if any(row is None for row in selected):
        raise PrepError("E_NOT_FOUND", "版本事件不存在，请刷新后重选")
    proposals = [dict_of(dict_of(row.get("data")).get("proposal")) for row in selected]
    if not all(proposals):
        raise PrepError("E_ARGS", "所选记录没有提案快照")
    if all(proposal.get("artifact", {}).get("sha256") for proposal in proposals):
        info = [inspect_git_patch(root, proposal_candidate(proposal_from_record(p))) for p in proposals]
        diff = git(root, "diff", "--binary", "--find-renames", info[1]["tree"], info[0]["tree"]).decode("utf-8")
        same = str(selected[0].get("proposal_id") or proposals[0].get("id") or "") == \
            str(selected[1].get("proposal_id") or proposals[1].get("id") or "")
        return {"ok": True, "basis": "git-tree", "diff": diff, "identical": not bool(diff),
                "baseSha": info[0]["base_rev"], "comparisonSha": info[1]["base_rev"],
                "label": "另一版本" if same else "另一个 Proposal"}
    identities = [str(row.get("proposal_id") or proposal.get("id") or "")
                  for row, proposal in zip(selected, proposals)]
    if not identities[0] or identities[0] != identities[1]:
        raise PrepError("E_ARGS", "请选择同一提案的两个版本")
    candidates = [dict_of(proposal.get("candidate")) for proposal in proposals]
    full = all(isinstance(candidate.get("new_text"), str) for candidate in candidates)
    full = full and bool(candidates[0].get("file")) and candidates[0].get("file") == candidates[1].get("file")
    texts = ([candidate["new_text"] for candidate in candidates] if full else
             [dict_of(proposal.get("artifact")).get("diff") for proposal in proposals])
    if not all(isinstance(text, str) and text for text in texts):
        return {"ok": False, "errors": ["版本缺少完整正文或补丁，无法比较"]}
    if any(len(text.encode("utf-8")) > SEED_LIMIT for text in texts):
        return {"ok": False, "errors": ["版本内容超过比较上限，请使用本地 Git 查看"]}
    lines = difflib.unified_diff(texts[0].splitlines(keepends=True),
                                texts[1].splitlines(keepends=True),
                                fromfile=ids[0], tofile=ids[1])
    diff = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                   for line in lines)
    return {"ok": True, "basis": "candidate-text" if full else "recorded-patch",
            "diff": diff, "identical": texts[0] == texts[1],
            "sourceDigests": [sha256_text(text) for text in texts]}

PROPOSAL_TASK_SCHEMA = "workbench-proposal-task-v1"
PROPOSAL_ROOT = ("workspace", "proposals")


def _now_stamp() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def proposal_name_for_ui(summary: str, limit: int = 60) -> str:
    lines = str(summary or "").splitlines()
    first = lines[0].strip() if lines else ""
    return first[:limit] + ("…" if len(first) > limit else "")


def _proposal_root(base: Path) -> Path:
    return base.joinpath(*PROPOSAL_ROOT)


def _proposal_id_for(name: str, requested: str = "") -> str:
    if requested:
        if not NAME_RE.match(requested):
            raise PrepError("E_ARGS", "提案编号只接受字母、数字与 . _ -")
        return requested
    digest = sha256_text(name)[:8]
    raw = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-._")[:48]
    if not raw:
        return "P-WB-" + digest
    if raw.upper().startswith("P-"):
        return raw[:64]
    return ("P-" + raw + "-" + digest)[:64]


def _store_rows(base: Path) -> List[Dict[str, Any]]:
    from evolve.store import open_store
    return open_store(base).read()


def _proposal_rows(base: Path) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    rows: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for row in _store_rows(base):
        data = row.get("data") if isinstance(row.get("data"), dict) else {}
        proposal = data.get("proposal")
        if isinstance(proposal, dict):
            rows.append((row, proposal))
    return rows


def _latest_proposal(base: Path, proposal_id: str) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    found = None
    for row, proposal in _proposal_rows(base):
        identity = str(row.get("proposal_id") or proposal.get("id") or "")
        if identity == proposal_id:
            found = (row, proposal)
    return found


def _task_dirs(base: Path) -> List[Path]:
    root = _proposal_root(base)
    if not root.is_dir():
        return []
    return sorted(path for path in root.glob("*/*") if path.is_dir())


def _task_dir(base: Path, task_id: str) -> Optional[Path]:
    for path in _task_dirs(base):
        if path.name == task_id:
            return path
    return None


def _task_instruction(request, contract, attribution):
    workspace = request["workspace"]
    lines = ["# 生成实际仓库修改", "", request["requirement"], "",
        "固定基线：`" + request["base_rev"] + "`。隔离工作区：`" + workspace + "`。",
        "只在该工作区修改；不要提交、切换基线、创建 PR 或修改主检出。",
        "先阅读 CLAUDE.md、相关源码、历史改进记录和下列证据：",
        json.dumps(attribution or {}, ensure_ascii=False, indent=2),
        "允许路径：" + ", ".join(contract.get("allowed_paths", [])),
        "禁止路径：" + ", ".join(contract.get("forbidden_paths", [])),
        ("修改范围：" + "、".join(request.get("scope_regions") or [])
         if len(request.get("scope_regions") or []) > 1
         else "对应区域：" + request["component"]),
        "配套测试只允许该区域登记的 test_paths；不能修改评分器或封存样本。",
        "执行所需语法检查和定向单测；保留命令、退出码及结果，不能声称未执行的检查已通过。",
        "修改完成后写 JSON 到 `" + request["outputPath"] + "`：",
        json.dumps({"summary": "具体改了什么以及原因", "expected": "改善指标和验收条件",
                    "risk": "潜在风险", "rollback": "恢复固定基线", "evidence": []},
                   ensure_ascii=False, indent=2),
        "导入器从工作区生成完整 Git Patch，不接受回复中的伪造 Diff。",
        "无法完成时写 {\"error\": \"具体失败原因\"}，不要生成可用提案。"]
    if request.get("previousPath"):
        lines += ["父提案快照：`" + request["previousPath"] + "`。",
                  "先读取该快照的 summary、expected、artifact、checks 和 evidence，核对已有修改与当前基线。"
                  "保留父提案目标，根据已记录的问题确定修改方案；不要只凭提案名称猜修改内容。"
                  "缺少原始修改、必要证据或可验证的改进依据时写 error 说明原因，不编造材料或为了派生而制造改动。"]
    if request.get("adaptation"):
        lines += ["本次任务是把原提案适配到已固定的最新目标基线：",
                  json.dumps(request["adaptation"], ensure_ascii=False, indent=2),
                  "读取父提案的原补丁，在本任务工作区按目标基线重做原提案意图、处理冲突。"
                  "已被目标分支实现的内容不重复添加。无法确认如何适配时写 error。"
                  "生成新的补丁版本，不修改原提案或原实验记录；原验证结论不适用于此版本，导入后需要重新验证。"]
    return "\n\n".join(lines)


def action_proposal_task(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    requirement = str(payload.get("requirement") or "").strip()
    target = str(payload.get("target") or "").strip()
    component = str(payload.get("component") or "").strip()
    derive_scope: List[str] = []
    if payload.get("derive") is True:
        parent_id = str(payload.get("proposalId") or "").strip()
        previous = _latest_proposal(base, parent_id) if parent_id else None
        if previous is None:
            return {"ok": False, "errors": ["父提案不存在；请刷新后重选"]}
        parent = previous[1]
        name = name or str(parent.get("summary") or parent_id).splitlines()[0]
        target, component = str(parent.get("target") or ""), str(parent.get("component") or "")
        derive_scope = list(parent.get("scope") or [])
        requirement = ("根据父提案的已有修改与证据审查当前实现，确定需要补充的修改并完成相关检查。"
                       "保留父提案目标与无关行为；没有修改依据时说明原因。"
                       + (("\n用户补充要求：\n" + requirement) if requirement else ""))
    if not name:
        return {"ok": False, "errors": ["请填写 Proposal 名称"]}
    if not requirement:
        return {"ok": False, "errors": ["请填写改动要求"]}
    if target not in TARGETS:
        return {"ok": False, "errors": ["未知 target {}".format(target or "（空）")]}
    region = resolve_region(component)
    if region is None:
        return {"ok": False, "errors": ["未知区域 {}".format(component or "（空）")]}
    if region.target_kind != target:
        return {"ok": False, "errors": ["区域 {} 属于 {}，不是 {}".format(
            component, region.target_kind, target)]}
    raw_scope = payload.get("scopeRegions") or payload.get("scope_regions") or derive_scope
    if isinstance(raw_scope, str):
        raw_scope = [raw_scope]
    scope_ids = [str(item).strip() for item in raw_scope if str(item).strip()] \
        if isinstance(raw_scope, list) else []
    if not scope_ids:
        scope_ids = [component]
    scope_regions = resolve_scope(scope_ids)
    if not scope_regions:
        return {"ok": False, "errors": ["修改范围没有可解析的已登记 Region"]}
    scope_ids = [item.id for item in scope_regions]
    if component not in scope_ids:
        scope_ids.append(component)
    scope_ids = [component] + [item for item in scope_ids if item != component]
    scope_regions = resolve_scope(scope_ids) or scope_regions
    scope_ids = [item.id for item in scope_regions]
    if target not in {item.target_kind for item in scope_regions}:
        return {"ok": False, "errors": ["修改范围不包含目标 " + target]}
    try:
        proposal_id = _proposal_id_for(name, str(payload.get("proposalId") or ""))
    except PrepError as exc:
        return {"ok": False, "errors": [str(exc)]}
    attribution_ref = payload.get("attribution")
    attribution = None
    if isinstance(attribution_ref, dict) and attribution_ref.get("id"):
        try:
            result = workbench_attribution.binding(base, {
                "target": target, "component": component, "attribution": attribution_ref})
        except ValueError as exc:
            return {"ok": False, "errors": ["归因结果不可用：" + str(exc)]}
        attribution = {
            "id": result.get("id"), "snapshotId": result.get("snapshotId"),
            "sourceId": result.get("sourceId"), "summary": result.get("summary"),
            "materials": result.get("materials", []),
            "attributions": result.get("attributions", []),
            "regions": [{"region": item.get("region"), "description": item.get("description"),
                         "change": item.get("change"), "explanation": item.get("explanation"),
                         "evidence": item.get("evidence", []), "citations": item.get("citations", [])}
                        for item in result.get("regions") or []],
        }
    contract_evidence = [attribution.get("summary")] if attribution else []
    contract_constraints = {"requirement": requirement, "proposal_name": name}
    try:
        if len(scope_regions) > 1:
            contracts = [
                proposal_request(item.target_kind, item.id, evidence=contract_evidence,
                                 constraints=contract_constraints)
                for item in scope_regions
            ]
            contract = dict(contracts[0])
            contract["allowed_paths"] = sorted({
                path for item in contracts for path in (item.get("allowed_paths") or [])})
            contract["forbidden_paths"] = sorted({
                path for item in contracts for path in (item.get("forbidden_paths") or [])})
            contract["required_checks"] = sorted({
                item for entry in contracts for item in (entry.get("required_checks") or [])})
            contract["scope_regions"] = scope_ids
            contract["prompt"] = (
                "多范围联合修改；所有文件必须同时属于以下已登记 Region 的授权资产："
                + "、".join(scope_ids))
        else:
            contract = proposal_request(
                target, component, evidence=contract_evidence,
                constraints=contract_constraints)
    except Exception as exc:
        return {"ok": False, "errors": ["提案合同读取失败：" + str(exc)]}
    candidate_origin = None
    if payload.get("source"):
        from evolve.proposal_engine import bind_candidate_source
        from evolve.store import open_store
        try:
            candidate_origin = bind_candidate_source(open_store(base), payload["source"], target, component, require_digest=True)
            if not candidate_origin.get("candidate_id"):
                return {"ok": False, "errors": ["Candidate 来源必须包含完整实验、运行和候选引用"]}
            original = action_candidate_read(root, base, _candidate_query(candidate_origin))
            if not original.get("ok"):
                return original
        except ValueError as exc:
            return {"ok": False, "errors": [str(exc)]}
    previous = _latest_proposal(base, proposal_id)
    if payload.get("proposalId") and previous is None:
        return {"ok": False, "errors": ["父提案不存在；请刷新后重选"]}
    parent_event = str(previous[0].get("event_id") or "") if previous else ""
    adaptation = None
    if payload.get("deliveryPlanId"):
        if payload.get("derive") is not True or previous is None:
            return {"ok": False, "errors": ["适配目标分支必须指定父提案"]}
        from evolve.proposal_delivery import adaptation_basis
        from evolve.proposal_engine import proposal_from_record
        try:
            adaptation = adaptation_basis(root, base, proposal_from_record(previous[1]), payload)
        except (ValueError, OSError) as exc:
            return {"ok": False, "errors": ["适配准备失败：" + str(exc)]}
    task_id = uuid.uuid4().hex[:16]
    bundle = _proposal_root(base) / proposal_id / task_id
    bundle.mkdir(parents=True, exist_ok=True)
    output = bundle / "proposal.json"
    request = {
        "schema": PROPOSAL_TASK_SCHEMA, "taskId": task_id,
        "proposalId": proposal_id, "name": name, "requirement": requirement,
        "target": target, "component": component,
        "attribution": ({key: attribution.get(key) for key in ("id", "snapshotId", "sourceId")}
                        if attribution else None),
        "parentEventId": parent_event or None,
        "outputPath": str(output),
        "createdAt": _now_stamp(),
    }
    if len(scope_regions) > 1:
        request["scope_regions"] = scope_ids
    if previous:
        previous_path = bundle / "previous.json"
        atomic_write_text(previous_path,
                          json.dumps(previous[1], ensure_ascii=False, indent=2) + "\n")
        request["previousPath"] = str(previous_path)
    from evolve.candidate import commit_rev, git
    request["base_rev"] = adaptation["base_rev"] if adaptation else commit_rev(root, "HEAD")
    if adaptation:
        request["adaptation"] = adaptation
    request["workspace"] = str(bundle / "worktree")
    request["parentProposalId"] = str(payload.get("proposalId") or "") or None
    git(root, "worktree", "add", "--detach", request["workspace"], request["base_rev"])
    if candidate_origin:
        request["source"] = candidate_origin
        request["candidateStatePath"] = str((root / original["statePath"]).resolve())
    instruction = _task_instruction(request, contract, attribution)
    if candidate_origin:
        instruction += "\n\n原始搜索 Candidate 引用：" + json.dumps(candidate_origin, ensure_ascii=False)
        instruction += "\n从已有 state 读取候选内容（单文本或完整文件映射），按 run/arm 定位并核对 text_digest：" + request["candidateStatePath"]
        instruction += "\n候选内容是修改依据，搜索评分不是正式验证结果。不要替换来源引用或原始内容哈希；联合修改必须覆盖候选记录中的全部修改文件。"
    atomic_write_text(bundle / "request.json", json.dumps(request, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(bundle / "AGENT-TASK.md", instruction)
    return {
        "ok": True, "taskId": task_id, "proposalId": proposal_id,
        "name": name, "dir": rel_path(root, bundle), "absolute": str(bundle),
        "outputPath": str(output), "instruction": instruction,
        "task": request, "parentEventId": parent_event or None,
        "warnings": (["已有同名提案；导入后记为它的新版本。"] if previous else []),
    }


def action_proposal_tasks(root: Path, base: Path,
                          payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    imported = set()
    for row in _store_rows(base):
        data = row.get("data") if isinstance(row.get("data"), dict) else {}
        workbench = data.get("workbench") if isinstance(data.get("workbench"), dict) else {}
        if workbench.get("taskId"):
            imported.add(str(workbench["taskId"]))
    rows = []
    for bundle in _task_dirs(base):
        request = _read_json(bundle / "request.json")
        if request is None:
            continue
        task_id = str(request.get("taskId") or bundle.name)
        rows.append({
            "taskId": task_id, "proposalId": str(request.get("proposalId") or ""),
            "name": str(request.get("name") or ""),
            "requirement": str(request.get("requirement") or ""),
            "target": str(request.get("target") or ""),
            "component": str(request.get("component") or ""),
            "createdAt": str(request.get("createdAt") or ""),
            "written": Path(str(request.get("outputPath") or "")).is_file(),
            "imported": task_id in imported,
            "dir": rel_path(root, bundle),
            "outputPath": str(request.get("outputPath") or ""),
        })
    rows.sort(key=lambda item: (str(item.get("createdAt") or ""), item["taskId"]), reverse=True)
    return {"ok": True, "tasks": rows, "errors": []}



def action_proposal_import(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    task_id = str(payload.get("taskId") or "").strip()
    if not task_id:
        return {"ok": False, "errors": ["缺少任务编号"]}
    bundle = _task_dir(base, task_id)
    if bundle is None:
        return {"ok": False, "errors": ["没有这个提案生成任务：{}".format(task_id)]}
    request = _read_json(bundle / "request.json") or {}
    output = Path(str(request.get("outputPath") or bundle / "proposal.json"))
    if not output.is_file():
        return {"ok": False, "reason": "not_written",
                "errors": ["Agent 还没有写出 proposal.json：{}".format(output)]}
    try:
        draft = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "errors": ["proposal.json 读不出：" + str(exc)]}
    if not isinstance(draft, dict):
        return {"ok": False, "errors": ["proposal.json 必须是 JSON 对象"]}
    proposal_id = str(request.get("proposalId") or "")
    if not proposal_id or not NAME_RE.match(proposal_id):
        return {"ok": False, "errors": ["任务里的提案编号不合法"]}
    draft = dict(draft)
    draft.setdefault("target_kind", request.get("target"))
    draft.setdefault("target_component", request.get("component"))
    requested_target = str(request.get("target") or "")
    requested_component = str(request.get("component") or "")
    if requested_target and str(draft.get("target_kind") or "") != requested_target:
        return {"ok": False, "errors": ["提案 target_kind 与任务不一致"]}
    if requested_component and str(draft.get("target_component") or "") != requested_component:
        return {"ok": False, "errors": ["提案 target_component 与任务不一致"]}
    requested_scope = request.get("scope_regions") or []
    if requested_scope:
        agent_scope = draft.get("scope_regions") or draft.get("scope") or []
        if isinstance(agent_scope, str):
            agent_scope = [agent_scope]
        if agent_scope and [str(item) for item in agent_scope] != [str(item) for item in requested_scope]:
            return {"ok": False, "errors": ["提案 scope 与任务不一致"]}
        draft["scope_regions"] = list(requested_scope)
    if draft.get("error"):
        return {"ok": False, "errors": ["Agent 未生成补丁：" + str(draft["error"])]}
    if not request.get("base_rev") or not request.get("workspace"):
        return {"ok": False, "errors": ["旧任务没有固定 Git 基线和隔离工作区；请重新生成任务"]}
    draft.update(base_rev=request["base_rev"], workspace=request["workspace"],
        source=request.get("source") or {"kind": "attribution" if request.get("attribution") else "manual",
                "task_id": task_id, "attribution": request.get("attribution")})
    if request.get("source"):
        original = action_candidate_read(root, base, _candidate_query(request["source"]))
        if not original.get("ok"):
            return original
    try:
        proposal = proposal_from_draft(proposal_id, draft,
            parent=request.get("parentProposalId"), root=root, store_base=base)
        proposal_id = proposal.id
    except Exception as exc:
        return {"ok": False, "errors": ["实际补丁校验失败：" + str(exc)]}
    from evolve.store import open_store
    store = open_store(base)
    for row in store.read():
        data = row.get("data") if isinstance(row.get("data"), dict) else {}
        workbench = data.get("workbench") if isinstance(data.get("workbench"), dict) else {}
        if str(workbench.get("taskId") or "") == task_id:
            previous = data.get("proposal") or {}
            if previous.get("artifact", {}).get("sha256") != proposal.artifact["sha256"]:
                return {"ok": False, "errors": ["任务已经导入，补丁已变化；请生成子提案任务"]}
            return {"ok": True, "existing": True, "proposalId": str(row.get("proposal_id")),
                    "eventId": str(row.get("event_id") or ""),
                    "name": proposal_name_for_ui(proposal.summary)}
    existing_proposal = store.get_proposal(proposal_id)
    if existing_proposal is not None:
        return {"ok": False, "errors": ["这份固定补丁已经注册：" + proposal_id]}
    event = store.append("proposal", {
        "proposal": proposal.to_dict(),
        "workbench": {
            "taskId": task_id, "request": request,
            "attribution": request.get("attribution"),
        },
    }, proposal_id=proposal_id, at=_now_stamp())
    return {"ok": True, "created": True, "proposalId": proposal_id,
            "eventId": str(event.get("event_id") or ""),
            "name": proposal_name_for_ui(proposal.summary),
            "summary": proposal.summary}


def action_proposal_export(root, base, payload):
    from evolve.proposal_engine import proposal_from_record, proposal_candidate
    from evolve.candidate import inspect_git_patch
    try:
        row, recorded = _proposal_for_validation(base, payload)
        if _legacy_proposal(recorded):
            return {"ok": False, "reason": "no_candidate",
                    "errors": ["这条提案没有固定补丁（旧记录），不能导出补丁。" + LEGACY_PROPOSAL_HINT]}
        proposal = proposal_from_record(recorded)
        info = inspect_git_patch(root, proposal_candidate(proposal))
    except Exception as exc:
        return {"ok": False, "errors": ["无法导出实际补丁：" + str(exc)]}
    bundle = base / "workspace" / "deliveries" / proposal.id
    bundle.mkdir(parents=True, exist_ok=True)
    patch = bundle / "proposal.patch"
    patch.write_bytes(proposal.artifact["diff"].encode("utf-8"))
    records = [r for r in _store_rows(base) if r.get("kind") == "experiment"
               and r.get("data", {}).get("proposal_ref", {}).get("id") == proposal.id]
    body = bundle / "PR-BODY.md"
    validation = ("尚未实验验证" if not records else "已有 {} 次验证；请审查实验结论。".format(len(records)))
    atomic_write_text(body, proposal.summary + "\n\n" + proposal.expected + "\n\n风险：" +
        proposal.risk + "\n\n" + validation + "\n\nProposal: " + proposal.id +
        "\nBase: " + info["base_rev"] + "\nPatch SHA256: " + info["sha256"] + "\n")
    work = bundle / "review-worktree"
    command = "\n".join([
        "git -C {} worktree add -b codex/review-{} {} {}".format(
            _shell_arg(root), proposal.id, _shell_arg(work), info["base_rev"]),
        "git -C {} apply --index {}".format(_shell_arg(work), _shell_arg(patch)),
        "git -C {} diff --cached --check".format(_shell_arg(work)),
        "git -C {} commit -m {}".format(_shell_arg(work), _shell_arg(proposal.summary.splitlines()[0])),
        "# {}；核对目标远端和基线后手动推送。".format(validation),
        "# gh pr create --draft --body-file {}".format(_shell_arg(body))])
    return {"ok": True, "proposalId": proposal.id, "patch": str(patch),
            "sha256": info["sha256"], "files": info["files"],
            "instruction": command, "body": str(body), "validation": validation}


def action_proposal_prs(root, base, payload):
    import _pr_status as prs
    from evolve.proposal_delivery import tracked_deliveries
    pid = payload.get("proposalId")
    if pid:
        _proposal_for_validation(base, payload)
    history = tracked_deliveries(root, base, pid, register=bool(payload.get("refresh")))
    registration_errors = {item["url"]: item["last_error"] for item in history
                           if (item.get("last_error") or {}).get("code") == "E_REGISTRATION"}
    warning = None
    if payload.get("refresh"):
        keys = list({item["pr_key"] for item in history if item.get("pr_key")})
        requested = payload.get("prKey")
        if requested:
            if requested not in keys:
                return {"ok": False, "errors": ["PR 不属于所选提案"]}
            keys = [requested]
        if keys:
            result = prs.refresh_records(root, keys=keys, force=True)
            warning = "部分 PR 查询失败，已保留上次确认的状态。" if not result.get("ok") else None
        history = tracked_deliveries(root, base, pid)
        for item in history:
            if item["url"] in registration_errors:
                item.update(last_error=registration_errors[item["url"]], match=None, validation_applicable=None)
        if registration_errors:
            warning = "部分 PR 链接登记失败，其他记录已继续刷新；请查看各条原因。"
    return {"ok": True, "deliveries": history, "warning": warning,
            "ledgerPath": str(prs.ledger_path(root))}


def action_proposal_delivery(root, base, payload):
    from evolve.proposal_engine import proposal_from_record
    from evolve.proposal_delivery import register_delivery, tracked_deliveries
    import _pr_status as prs
    try:
        row, recorded = _proposal_for_validation(base, payload)
        if _legacy_proposal(recorded):
            return {"ok": False, "reason": "no_candidate",
                    "errors": ["这条提案没有固定补丁（旧记录），不能关联 PR。" + LEGACY_PROPOSAL_HINT]}
        proposal = proposal_from_record(recorded)
        repo, number = payload.get("repo"), int(payload.get("number") or 0)
        url = payload.get("url") or (f"https://github.com/{repo}/pull/{number}" if repo and number > 0 else "")
        key = prs.track_pr(root, url, {"kind": "proposal", "id": proposal.id, "store": str(Path(base).resolve())})
        refreshed = prs.refresh_records(root, keys=[key], force=True)
        live = prs.load_ledger(root)["tracked_prs"][key]
        saved = register_delivery(root, base, proposal.id, {
            "repo": live["repo"], "number": live["number"], "url": live["url"],
            "head_sha": live.get("head_sha"), "base_sha": live.get("base_sha"),
            "target_branch": live.get("target_branch"),
            "proposal_ref": {"id": proposal.id, "base_rev": proposal.artifact["base_rev"],
                             "patch_sha256": proposal.artifact["sha256"]}})
        return {"ok": True, "delivery": tracked_deliveries(root, base, proposal.id)[-1],
                "warning": (live.get("last_error") or {}).get("message") if not refreshed.get("ok") else None}
    except (ValueError, OSError, prs.LedgerError) as exc:
        return {"ok": False, "errors": ["PR 关联失败：" + str(exc)]}


def _delivery_action(root, base, payload, action):
    from evolve import proposal_delivery as delivery
    from evolve.proposal_engine import proposal_from_record
    try:
        if action in ("batch-preview", "batch-validate", "batch-prepare", "batch-create"):
            selected = payload.get("items")
            if not isinstance(selected, list) or len(selected) < 2:
                return {"ok": False, "errors": ["请至少选择两个提案版本"]}
            proposals = []
            for item in selected:
                if not isinstance(item, dict) or not item.get("proposalEventId"):
                    return {"ok": False, "errors": ["每个提案都必须指定固定版本"]}
                _, record = _proposal_for_validation(base, item)
                if _legacy_proposal(record):
                    return {"ok": False, "errors": ["所选版本没有固定补丁"]}
                proposals.append(proposal_from_record(record))
            revision = str(payload.get("targetSha") or "").strip()
            if action in ("batch-preview", "batch-validate") and not revision:
                return {"ok": False, "errors": ["请选择目标 Commit"]}
            if action == "batch-preview":
                return delivery.preview_batch(root, proposals, revision)
            if action == "batch-prepare":
                run_id = str(payload.get("validationId") or "")
                if not NAME_RE.match(run_id):
                    return {"ok": False, "errors": ["组合验证 id 不合法"]}
                validation_path = base / "workspace" / "batches" / run_id / "batch-validation.json"
                return delivery.prepare_batch_delivery(root, base, proposals, validation_path, payload)
            if action == "batch-create":
                return delivery.create_batch_delivery(root, base, proposals, payload)
            paths, _, _, errors = _resolve_validation_samples(root, base, payload.get("samples"))
            if errors:
                return {"ok": False, "errors": errors}
            from evolve.cli.common import policy_for
            from evolve.stage_runner import load_argv
            policy = policy_for(SimpleNamespace(root=str(root),
                policy=str(payload.get("policy") or "") or None))
            run_id = str(payload.get("id") or "")
            if not NAME_RE.match(run_id):
                return {"ok": False, "errors": ["组合验证 id 不合法"]}
            output = base / "workspace" / "batches" / run_id
            return delivery.validate_batch(root, proposals, revision, paths, output,
                policy, load_argv(str(payload.get("runner") or "")),
                Path(str(payload.get("judge") or "")))
        if action == "refs":
            return {"ok": True, "refs": delivery.main_refs(root, base)}
        if action == "refresh":
            return {"ok": True, "refs": delivery.refresh_main(root, base, payload.get("target"))}
        if action == "defaults":
            return {"ok": True, **delivery.defaults(root)}
        if action == "agent-defaults":
            return {"ok": True, **delivery.agent_defaults(root)}
        if action in ("preview", "create"):
            if action == "create" and not payload.get("targetRepo"):
                target = delivery.plan_target(base, payload)
                if target:
                    payload = dict(payload, targetRepo=target)
            degraded = delivery.agent_delivery_required(root, payload, action)
            if degraded:
                return degraded
        row, record = _proposal_for_validation(base, payload)
        if _legacy_proposal(record):
            return {"ok": False, "reason": "no_candidate",
                    "errors": ["这条提案没有固定补丁（旧记录），不能创建 PR。" + LEGACY_PROPOSAL_HINT]}
        proposal = proposal_from_record(record)
        if action == "agent-task":
            return delivery.prepare_agent_task(root, base, proposal, payload)
        return (delivery.prepare if action == "preview" else delivery.create)(root, base, proposal, payload)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "errors": [str(exc)]}


def _validation_bundle_root(base: Path) -> Path:
    return base / "workspace" / "validation"


def _proposal_for_validation(base: Path, payload: Dict[str, Any]):
    event_id = str(payload.get("proposalEventId") or "").strip()
    proposal_id = str(payload.get("proposalId") or "").strip()
    rows = _proposal_rows(base)
    if event_id:
        for row, proposal in rows:
            if str(row.get("event_id") or "") == event_id:
                return row, proposal
        raise PrepError("E_NOT_FOUND", "找不到所选提案版本，请刷新后重选")
    if not proposal_id:
        raise PrepError("E_ARGS", "缺少提案编号")
    selected = None
    for row, proposal in rows:
        identity = str(row.get("proposal_id") or proposal.get("id") or "")
        if identity == proposal_id:
            selected = (row, proposal)
    if selected is None:
        raise PrepError("E_NOT_FOUND", "找不到提案 {}".format(proposal_id))
    return selected


def _resolve_validation_samples(root: Path, base: Path,
                                raw: Any) -> Tuple[List[str], List[str], List[str], List[str]]:
    """样本可以填 id，也可以填路径；统一换成命令要的文件路径，并保留 id 供界面显示。"""
    store = SampleStore(base=base)
    paths: List[str] = []
    ids: List[str] = []
    warnings: List[str] = []
    errors: List[str] = []
    for item in raw or []:
        text = str(item or "").strip()
        if not text:
            continue
        if text.endswith((".yaml", ".yml")) or "/" in text or "\\" in text:
            path = Path(text)
            if not path.is_absolute():
                path = root / path
            if not path.is_file():
                errors.append("样本文件不存在：{}".format(text))
                continue
            try:
                sample = store.require(path.stem)
            except StoreError as exc:
                errors.append("样本文件不在样本库：{}".format(exc))
                continue
            local = store.path_for(sample.id).resolve()
            core = store.core_path_for(sample.id).resolve()
            if path.resolve() not in (local, core):
                errors.append("样本文件不在样本库：{}".format(text))
                continue
            if sample.purpose != "evaluation":
                errors.append("{} 是 {} 用途，不是评估样本".format(sample.id, sample.purpose))
                continue
            if sample.status != "active":
                warnings.append("{} 状态是 {}，不是 active。".format(sample.id, sample.status))
            paths.append(rel_path(root, path))
            ids.append(sample.id)
            continue
        try:
            sample = store.require(text)
        except StoreError as exc:
            errors.append("样本不可用：{}".format(exc))
            continue
        if sample.purpose != "evaluation":
            errors.append("{} 是 {} 用途，不是评估样本".format(sample.id, sample.purpose))
            continue
        if sample.status != "active":
            warnings.append("{} 状态是 {}，不是 active。".format(sample.id, sample.status))
        local = store.path_for(sample.id)
        core = store.core_path_for(sample.id)
        path = local if local.is_file() else core
        if not path.is_file():
            errors.append("样本 {} 没有文件".format(sample.id))
            continue
        paths.append(rel_path(root, path))
        ids.append(sample.id)
    return paths, ids, warnings, errors


LEGACY_PROPOSAL_HINT = ("在「提案管理 → 提案详情」点「派生新提案」，"
                        "生成任务并在新会话写回后导入，用导入后的新提案继续。")


def _legacy_proposal(recorded: Dict[str, Any]) -> bool:
    artifact = recorded.get("artifact") if isinstance(recorded.get("artifact"), dict) else {}
    return not artifact.get("sha256")


def action_validation_package(root: Path, base: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    try:
        row, recorded = _proposal_for_validation(base, payload)
    except PrepError as exc:
        return {"ok": False, "errors": [str(exc)]}
    proposal = copy.deepcopy(recorded)
    proposal_id = str(row.get("proposal_id") or proposal.get("id") or "")
    event_id = str(row.get("event_id") or "")
    candidate = proposal.get("candidate")
    if not proposal.get("artifact", {}).get("sha256"):
        return {"ok": False, "reason": "no_candidate",
                "errors": ["这条提案没有固定补丁（旧记录），不能生成验证执行包。" + LEGACY_PROPOSAL_HINT]}
    target = str(proposal.get("target") or "")
    component = str(proposal.get("component") or "")
    if target not in TARGETS or resolve_region(component) is None:
        return {"ok": False, "errors": ["提案的 target/component 不在当前改动面上"]}
    paths, sample_ids, warnings, sample_errors = _resolve_validation_samples(
        root, base, payload.get("samples"))
    if sample_errors:
        return {"ok": False, "errors": sample_errors}
    if not paths:
        return {"ok": False, "errors": ["至少选择一条验证样本"]}
    name = _safe_id(str(payload.get("id") or "validate-" + proposal_id[:28] + "-" + uuid.uuid4().hex[:8]),
                    {"proposalId": proposal_id, "eventId": event_id})
    bundle = _validation_bundle_root(base) / name
    if bundle.exists() and any(bundle.iterdir()) and not payload.get("overwrite"):
        return {"ok": False, "exists": True,
                "errors": ["验证执行包 {} 已存在；改名，或勾选覆盖后重试。".format(name)]}
    raw_output = str(payload.get("output") or "").strip()
    if raw_output:
        output = Path(raw_output).expanduser()
        if not output.is_absolute():
            output = root / output
    else:
        output = bundle / "flow"
    if output.exists():
        return {"ok": False, "errors": ["验证输出目录已存在：{}".format(output)]}
    bundle.mkdir(parents=True, exist_ok=True)
    validation = {
        "schema": VALIDATION_SCHEMA, "id": name,
        "proposalId": proposal_id, "proposalEventId": event_id,
        "samples": paths, "sampleIds": sample_ids,
        "judge": str(payload.get("judge") or "").strip(),
        "runner": str(payload.get("runner") or "").strip(),
        "policy": str(payload.get("policy") or "").strip(),
        "output": str(output), "createdAt": _now_stamp(),
    }
    from evolve.proposal_engine import proposal_from_record, proposal_candidate
    from evolve.candidate import inspect_git_patch
    try:
        inspect_git_patch(root, proposal_candidate(proposal_from_record(proposal)))
    except Exception as exc:
        return {"ok": False, "errors": ["固定补丁不可验证：" + str(exc)]}
    draft = proposal
    validation["sample_sha256"] = {str((root / path).resolve()): hashlib.sha256((root / path).read_bytes()).hexdigest() for path in paths}
    try:
        sample_store = SampleStore(base=base)
        validation["sample_purposes"] = {
            sample_id: sample_store.require(sample_id).purpose for sample_id in sample_ids
        }
    except StoreError as exc:
        return {"ok": False, "errors": ["样本用途读取失败：" + str(exc)]}
    validation["model"] = payload.get("model") or None
    validation["environment"] = payload.get("environment") or None
    from evolve.flow import SCORING, VALIDATION_METRICS
    from evolve.cli.common import policy_for
    from evolve.policy import policy_hash
    if validation["policy"]:
        validation["policy"] = str((root / validation["policy"]).resolve())
    resolved_policy = policy_for(SimpleNamespace(root=str(root), policy=validation["policy"]))
    validation["policy_sha256"] = policy_hash(resolved_policy)
    validation["scoring"] = dict(SCORING)
    validation["metrics"] = list(VALIDATION_METRICS)
    validation["acceptance"] = {"policy": validation["policy"] or "repository default", "note": payload.get("acceptance") or None}
    repetitions = payload.get("repetitions", 1)
    if isinstance(repetitions, bool) or not isinstance(repetitions, int) or not 1 <= repetitions <= 20:
        return {"ok": False, "errors": ["重复次数必须为 1 到 20"]}
    validation["repetitions"] = repetitions
    validation["proposal_ref"] = {"id": proposal_id,
        "base_rev": proposal["artifact"]["base_rev"],
        "patch_sha256": proposal["artifact"]["sha256"]}
    proposal_path = bundle / "proposal.json"
    validation_path = bundle / "validation.json"
    task_path = bundle / "AGENT-TASK.md"
    atomic_write_text(proposal_path, json.dumps(draft, ensure_ascii=False, indent=2) + "\n")
    validation["configPath"] = str(validation_path)
    atomic_write_text(validation_path, json.dumps(validation, ensure_ascii=False, indent=2) + "\n")
    command = "\n".join(_validation_command(root, proposal_path, validation,
        output if repetitions == 1 else output / ("repeat-" + str(i + 1))) for i in range(repetitions))
    instruction = "\n".join([
        "# 验证实验：{}".format(name), "",
        "提案：`{}`（版本事件 `{}`）。".format(proposal_id, event_id),
        "由你（Agent）执行下面的验证实验；不要要求用户手动跑 runner 或回写 judge。",
        "运行下面命令一次；结果写回 RSIStore，只产出验证结果，不生成新提案。如需 --dry-run 预检，必须另用不同的 --output 目录。",
        "", "```bash", command, "```", "",
        "固定模型与环境：" + json.dumps({"model": validation["model"], "environment": validation["environment"]}, ensure_ascii=False),
        "每次运行使用相同补丁，独立保存结果；模型或环境无法落实时停止并报告。",
        "评分：二元 0/1；judge 必须带 meta.agent，并给每条样本 baseline/candidate 分数。",
        "边界：只接受 purpose=evaluation 的样本；test/holdout 与 core regression 不进入验证。",
        "不要修改 proposal.json 或评分标准。",
    ])
    atomic_write_text(task_path, instruction)
    return {
        "ok": True, "schema": VALIDATION_SCHEMA, "id": name,
        "dir": rel_path(root, bundle), "absolute": str(bundle),
        "files": {"proposal": rel_path(root, proposal_path),
                  "validation": rel_path(root, validation_path),
                  "task": rel_path(root, task_path)},
        "proposalId": proposal_id, "proposalEventId": event_id,
        "command": command, "instruction": instruction, "output": str(output),
        "warnings": warnings,
    }


def _validation_expected_ref(validation: Optional[Dict[str, Any]],
                             proposal: Optional[Dict[str, Any]]) -> Dict[str, str]:
    keys = ("id", "base_rev", "patch_sha256")
    if isinstance(validation, dict):
        reference = validation.get("proposal_ref")
        if isinstance(reference, dict) and all(
                isinstance(reference.get(key), str) and reference[key].strip()
                for key in keys):
            return {key: reference[key].strip() for key in keys}
    artifact = proposal.get("artifact") if isinstance(proposal, dict) else None
    proposal_id = str((validation or {}).get("proposalId") or "")
    if isinstance(artifact, dict) and proposal_id:
        base = str(artifact.get("base_rev") or "").strip()
        patch = str(artifact.get("sha256") or "").strip()
        if base and patch:
            return {"id": proposal_id, "base_rev": base, "patch_sha256": patch}
    return {}


def _validation_ref_matches(value: Any, expected: Dict[str, str]) -> bool:
    if not isinstance(value, dict) or not expected:
        return False
    return all(str(value.get(key) or "").strip() == expected[key]
               for key in ("id", "base_rev", "patch_sha256"))


def _validation_read_events(base: Path) -> Tuple[List[Dict[str, Any]], str]:
    try:
        from evolve.store import open_store
        return open_store(base).read("experiment"), ""
    except Exception as exc:  # 列表仍要能读，完成状态退回未确认
        return [], "验证实验记录读不出：{}".format(exc)


def _validation_completed_runs(events: List[Dict[str, Any]],
                               validation: Optional[Dict[str, Any]],
                               proposal: Optional[Dict[str, Any]],
                               output: Path) -> int:
    """按包 id、固定提案引用、各次独立 run_id 计数，不靠共享父目录猜。"""
    if not isinstance(validation, dict):
        return 0
    expected = _validation_expected_ref(validation, proposal)
    package_id = str(validation.get("id") or "").strip()
    created_at = str(validation.get("createdAt") or "").strip()
    output_text = str(output)
    if not expected or not package_id or not created_at:
        return 0
    runs = set()
    for event in events or []:
        if not isinstance(event, dict):
            continue
        data = event.get("data")
        if not isinstance(data, dict) or str(data.get("phase") or "") != "validation":
            continue
        experiment = data.get("experiment")
        validation_block = (experiment.get("validation")
                            if isinstance(experiment, dict) else None)
        validation_input = (validation_block.get("input")
                            if isinstance(validation_block, dict) else None)
        if not isinstance(validation_input, dict):
            continue
        if str(validation_input.get("id") or "") != package_id:
            continue
        if str(validation_input.get("createdAt") or "") != created_at:
            continue
        if str(validation_input.get("output") or "") != output_text:
            continue
        if not _validation_ref_matches(validation_input.get("proposal_ref"), expected):
            continue
        event_ref = data.get("proposal_ref")
        if not event_ref and isinstance(experiment, dict):
            event_ref = experiment.get("proposal_ref")
        if not _validation_ref_matches(event_ref, expected):
            continue
        conclusion = data.get("conclusion") if isinstance(data.get("conclusion"), dict) else {}
        decision = str(conclusion.get("decision")
                       or (experiment.get("decision") if isinstance(experiment, dict) else "")
                       or "")
        if decision not in VALIDATION_DECISIONS:
            continue
        run_id = str(data.get("run_id") or "").strip()
        if not run_id:
            continue
        runs.add(run_id)
    return len(runs)


def _validation_package_problems(validation: Optional[Dict[str, Any]],
                                 proposal: Optional[Dict[str, Any]],
                                 instruction: Optional[str]) -> List[str]:
    problems: List[str] = []
    if validation is None:
        problems.append("缺 validation.json 或内容不是对象")
    else:
        for key in ("id", "proposalId", "output"):
            value = validation.get(key)
            if not isinstance(value, str) or not value.strip():
                problems.append("validation.{} 缺失或不是字符串".format(key))
        samples = validation.get("samples")
        if not isinstance(samples, list):
            problems.append("validation.samples 不是列表")
        elif not samples:
            problems.append("validation.samples 为空")
        elif not all(isinstance(item, str) and item.strip() for item in samples):
            problems.append("validation.samples 含非字符串项")
        if "sampleIds" in validation:
            sample_ids = validation.get("sampleIds")
            if not isinstance(sample_ids, list) or not all(
                    isinstance(item, str) and item.strip() for item in sample_ids):
                problems.append("validation.sampleIds 不是字符串列表")
        repetitions = validation.get("repetitions", 1)
        if (isinstance(repetitions, bool) or not isinstance(repetitions, int)
                or not 1 <= repetitions <= 20):
            problems.append("validation.repetitions 不是 1 到 20 的整数")
    if not isinstance(proposal, dict) or not proposal:
        problems.append("缺 proposal.json 或内容不是对象")
    elif isinstance(validation, dict):
        validation_id = str(validation.get("proposalId") or "").strip()
        proposal_id = str(proposal.get("id") or "").strip()
        if not proposal_id or proposal_id != validation_id:
            problems.append(
                "validation.proposalId 与 proposal.json 的 id 不一致："
                "{} != {}".format(validation_id or "未记录", proposal_id or "未记录"))
        reference = validation.get("proposal_ref")
        artifact = proposal.get("artifact") if isinstance(proposal.get("artifact"), dict) else {}
        if not isinstance(reference, dict):
            problems.append("validation.proposal_ref 缺失；不能核对固定提交与补丁摘要")
        else:
            if str(reference.get("id") or "") != validation_id:
                problems.append("validation.proposal_ref.id 与 validation.proposalId 不一致")
            if str(reference.get("base_rev") or "") != str(artifact.get("base_rev") or ""):
                problems.append("validation.proposal_ref.base_rev 与 proposal.json 的固定提交不一致")
            if str(reference.get("patch_sha256") or "") != str(artifact.get("sha256") or ""):
                problems.append("validation.proposal_ref.patch_sha256 与 proposal.json 的补丁摘要不一致")
    if instruction is None:
        problems.append("缺 AGENT-TASK.md")
    elif not instruction.strip():
        problems.append("AGENT-TASK.md 为空")
    return problems


def _validation_package_info(root: Path, base: Path, bundle: Path,
                             events: Optional[List[Dict[str, Any]]] = None,
                             events_error: str = "") -> Dict[str, Any]:
    validation = _read_json(bundle / "validation.json")
    proposal = _read_json(bundle / "proposal.json")
    task_path = bundle / "AGENT-TASK.md"
    instruction: Optional[str] = None
    task_error = ""
    if task_path.is_file():
        try:
            instruction = read_text(task_path)
        except PrepError as exc:
            task_error = "AGENT-TASK.md 读不出：{}".format(exc)
    problems = _validation_package_problems(validation, proposal, instruction)
    if task_error:
        problems.append(task_error)
    if events is None:
        events, read_error = _validation_read_events(base)
        if read_error and not events_error:
            events_error = read_error
    if events_error:
        problems.append(events_error)
    output_value = validation.get("output") if isinstance(validation, dict) else None
    output = (Path(output_value) if isinstance(output_value, str) and output_value.strip()
              else bundle / "flow")
    completed_runs = _validation_completed_runs(events, validation, proposal, output)
    expected_runs = (validation.get("repetitions", 1)
                     if isinstance(validation, dict) else 1)
    if (isinstance(expected_runs, bool) or not isinstance(expected_runs, int)
            or not 1 <= expected_runs <= 20):
        expected_runs = 1
    broken = any(item in problems for item in (
        "缺 validation.json 或内容不是对象",
        "缺 proposal.json 或内容不是对象",
        "缺 AGENT-TASK.md",
        "AGENT-TASK.md 为空",
    )) or any(item.startswith(("validation.", "AGENT-TASK.md 读不出"))
               for item in problems)
    if broken:
        status = "broken"
    elif completed_runs >= expected_runs:
        status = "done"
    elif completed_runs or output.exists() or (bundle / "conclusions.jsonl").is_file():
        status = "unconfirmed"
    else:
        status = "new"
    samples = validation.get("samples") if isinstance(validation, dict) else None
    return {
        "validation": validation,
        "proposal": proposal,
        "instruction": instruction if instruction is not None else "",
        "output": output,
        "status": status,
        "broken": broken,
        "problems": problems,
        "samples": len(samples) if isinstance(samples, list) else None,
        "completedRuns": completed_runs,
        "expectedRuns": expected_runs,
    }


def action_validation_packages(root: Path, base: Path,
                               payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    root_dir = _validation_bundle_root(base)
    rows: List[Dict[str, Any]] = []
    errors: List[str] = []
    if root_dir.is_dir():
        events, events_error = _validation_read_events(base)
        for bundle in sorted(root_dir.iterdir()):
            if not bundle.is_dir() or bundle.name.startswith("."):
                continue
            try:
                info = _validation_package_info(
                    root, base, bundle, events=events, events_error=events_error)
                validation = info["validation"] or {}
                proposal = info["proposal"] or {}
                errors.extend("{}：{}".format(bundle.name, item)
                              for item in info["problems"])
                rows.append({
                    "id": str(validation.get("id") or bundle.name),
                    "proposalId": str(validation.get("proposalId") or ""),
                    "proposalEventId": str(validation.get("proposalEventId") or ""),
                    "name": (proposal_name_for_ui(proposal.get("summary"))
                             if isinstance(proposal, dict) else ""),
                    "samples": info["samples"],
                    "createdAt": str(validation.get("createdAt") or ""),
                    "output": str(info["output"]),
                    "status": info["status"],
                    "completedRuns": info["completedRuns"],
                    "expectedRuns": info["expectedRuns"],
                    "dir": rel_path(root, bundle),
                    "broken": info["broken"],
                    "errors": info["problems"],
                })
            except Exception as exc:  # 一个坏包不能挡住其余包
                errors.append("{}：{}".format(bundle.name, exc))
                rows.append({
                    "id": bundle.name, "proposalId": "", "proposalEventId": "",
                    "name": "", "samples": None, "createdAt": "",
                    "output": "", "status": "broken", "completedRuns": 0,
                    "expectedRuns": 1,
                    "dir": rel_path(root, bundle), "broken": True,
                    "errors": [str(exc)],
                })
    rows.sort(key=lambda item: (str(item.get("createdAt") or ""), item["id"]), reverse=True)
    return {"ok": True, "packages": rows, "errors": errors}


def action_validation_package_load(root: Path, base: Path,
                                   payload: Dict[str, Any]) -> Dict[str, Any]:
    name = str(payload.get("id") or "").strip()
    if not NAME_RE.match(name):
        return {"ok": False, "errors": ["验证执行包 id 不合法"]}
    bundle = _validation_bundle_root(base) / name
    if not bundle.is_dir():
        return {"ok": False, "errors": ["没有验证执行包 {}".format(name)]}
    try:
        info = _validation_package_info(root, base, bundle)
    except Exception as exc:
        return {"ok": False, "broken": True, "id": name,
                "errors": ["验证执行包读不出：{}".format(exc)]}
    validation = info["validation"] or {}
    proposal = info["proposal"] or {}
    record = _read_json(bundle / "proposal-record.json") or proposal
    result = {
        "ok": not info["broken"],
        "broken": info["broken"],
        "id": name, "dir": rel_path(root, bundle),
        "absolute": str(bundle), "validation": validation,
        "proposal": proposal, "record": record,
        "instruction": info["instruction"],
        "status": info["status"],
        "completedRuns": info["completedRuns"],
        "expectedRuns": info["expectedRuns"],
        "errors": info["problems"],
    }
    if info["broken"]:
        result.setdefault("errors", [])
    return result


def _attribution(function, *args):
    """归因服务的输入错误（选错 trace、trace 已变、Agent 结果不合法）是可照做的业务错误。"""
    try:
        return function(*args)
    except (ValueError, OSError, TraceSourceError) as exc:
        raise PrepError("E_ARGS", str(exc)) from exc


def action_mount(root: Path, base: Path, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """首屏一次取齐：引导数据、执行包清单、验证执行包与索引，省掉多次进程启动。"""
    from evolve.store import open_store
    from rsi_observatory import build_list, build_proposals, build_source
    store = open_store(base)
    rows = store.read()
    source = build_source(store)
    listing = build_list(rows, source)
    proposals = build_proposals(rows, source)
    from evolve.proposal_delivery import tracked_deliveries
    try:
        deliveries = tracked_deliveries(Path(root).resolve(), base)
        for proposal in proposals["proposals"]:
            proposal["deliveries"] = [item for item in deliveries
                                     if item["proposalId"] == proposal["proposalId"]]
    except (ValueError, OSError, RuntimeError) as exc:
        proposals.setdefault("warnings", []).append("PR 记录不可读：" + str(exc))
    preps = action_preps(root, base)
    packages = action_validation_packages(root, base)
    runs = action_runs(root, base)
    try:
        bootstrap = action_bootstrap(root, base)
    except Exception as exc:
        bootstrap = {"ok": False, "error": "准备数据读取失败：" + str(exc)}
    return {
        "ok": True,
        "bootstrap": bootstrap,
        "preps": preps.get("preps", []),
        "validationPackages": packages.get("packages", []),
        "validationPackageErrors": packages.get("errors", []),
        "runs": runs.get("runs", []),
        "list": listing,
        "proposals": proposals.get("proposals", []),
        "warnings": proposals.get("warnings", []),
    }


def action_explore_state(root: Path, base: Path, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """探索首屏的两个读：种子文件与本次实际参数，一次取齐。"""
    draft = payload.get("draft") if isinstance(payload, dict) and isinstance(payload.get("draft"), dict) else {}
    seed = action_seed_files(root, {"target": draft.get("target"), "component": draft.get("component")})
    effective = action_effective(root, base, {"draft": draft})
    return {
        "ok": True,
        "seedFiles": (seed or {}).get("files") or [],
        "effective": effective,
    }


def action_scope_preview(root: Path, base: Path, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """在生成前预览所选范围实际会授权并纳入 C0 的文件，不改仓库。"""
    draft = payload.get("draft") if isinstance(payload, dict) and isinstance(payload.get("draft"), dict) else {}
    raw = draft.get("scopeRegions")
    if isinstance(raw, str):
        raw = [raw]
    scope = resolve_scope(raw or []) if raw else []
    if not scope:
        return {"ok": False, "error": {"message": "还没有选择修改范围。请先选一个资产类别或可改方面。"}}
    revision = str(draft.get("baseRev") or _git_head(root) or "")
    if not revision:
        return {"ok": False, "error": {"message": "这个检出没有固定 Git 基线，无法预览自动初始版本。"}}
    try:
        files = _scope_seed_files(
            root, revision, scope, draft.get("scopeInclude"), draft.get("scopeExclude"))
    except PrepError as exc:
        return {"ok": False, "error": {"message": str(exc)}}
    rows = [{"path": name, "bytes": len(text.encode("utf-8"))}
            for name, text in sorted(files.items())]
    return {
        "ok": True,
        "revision": revision,
        "count": len(rows),
        "totalBytes": sum(row["bytes"] for row in rows),
        "files": rows,
        "limits": {"files": SEED_FILES_LIMIT, "bytes": SEED_FILES_BYTES_LIMIT},
    }


ACTIONS = {
    "proposal-pr-agent-defaults": lambda r, b, p: _delivery_action(r, b, p, "agent-defaults"),
    "proposal-pr-agent-task": lambda r, b, p: _delivery_action(r, b, p, "agent-task"),
    "trace-step": lambda root, base, payload: _attribution(
        workbench_attribution.trace_step, root, payload),
    "scenario-files": action_scenario_files,
    "config-render": action_config_render,
    "config-backups": action_config_backups,
    "config-restore": action_config_restore,
    "attribution-prepare": action_attribution_prepare,
    "proposal-compare": action_proposal_compare,
    "proposal-refs": lambda r, b, p: _delivery_action(r, b, p, "refs"),
    "proposal-refresh-main": lambda r, b, p: _delivery_action(r, b, p, "refresh"),
    "proposal-pr-defaults": lambda r, b, p: _delivery_action(r, b, p, "defaults"),
    "proposal-pr-preview": lambda r, b, p: _delivery_action(r, b, p, "preview"),
    "proposal-batch-preview": lambda r, b, p: _delivery_action(r, b, p, "batch-preview"),
    "proposal-batch-validate": lambda r, b, p: _delivery_action(r, b, p, "batch-validate"),
    "proposal-batch-prepare": lambda r, b, p: _delivery_action(r, b, p, "batch-prepare"),
    "proposal-batch-create": lambda r, b, p: _delivery_action(r, b, p, "batch-create"),
    "proposal-pr-create": lambda r, b, p: _delivery_action(r, b, p, "create"),
    "proposal-task": action_proposal_task,
    "proposal-tasks": action_proposal_tasks,
    "proposal-import": action_proposal_import,
    "proposal-export": action_proposal_export,
    "proposal-delivery": action_proposal_delivery,
    "proposal-prs": action_proposal_prs,
    "validation-package": action_validation_package,
    "validation-packages": action_validation_packages,
    "validation-package-load": action_validation_package_load,
    "traces": lambda root, base, payload: _attribution(workbench_attribution.catalog, root),
    "attribute": lambda root, base, payload: _attribution(
        workbench_attribution.analyze, root, base, payload.get("traces")),
    "attributions": lambda root, base, payload: _attribution(workbench_attribution.history, base),
    "attribution-task": lambda root, base, payload: _attribution(
        workbench_attribution.agent_task, root, base, payload.get("traces")),
    "attribution-import": lambda root, base, payload: _attribution(
        workbench_attribution.agent_import, root, base, payload.get("taskId")),
    "bootstrap": lambda root, base, payload: action_bootstrap(root, base),
    "mount": action_mount,
    "explore-state": action_explore_state,
    "scope-preview": action_scope_preview,
    "read": action_read,
    "validate": action_validate,
    "save": action_save,
    "seed-files": lambda root, base, payload: action_seed_files(root, payload),
    "seed-slice": action_seed_slice,
    "effective": action_effective,
    "materials": action_materials,
    "protocol": action_protocol,
    "generate": action_generate,
    "preps": lambda root, base, payload: action_preps(root, base),
    "prep-load": action_prep_load,
    "runs": lambda root, base, payload: action_runs(root, base),
    "run-monitor": action_run_monitor,
    "run-start": action_run_start,
    "run-control": action_run_control,
    "run-session-bind": action_run_session_bind,
    "candidate-read": action_candidate_read,
    "candidate-proposal": action_candidate_proposal,
    "proposal-candidate": action_proposal_candidate,
    "candidate-fork": action_candidate_fork,
    "validation-save": action_validation_save,
    "validation-task": action_validation_task,
    "validation-read": action_validation_read,
    "judge-preview": action_judge_preview,
    "validation-finalize": action_validation_finalize,
}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="DSH 实验台本地准备桥")
    parser.add_argument("action", choices=sorted(ACTIONS))
    parser.add_argument("--payload-file", default=None)
    parser.add_argument("--root", default=None)
    parser.add_argument("--base", default=None)
    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else Path.cwd().resolve()
    base = config_root(root, args)
    payload = _json_file(args.payload_file)
    try:
        expected_base = (root / ".s2-replay" / "evolve").resolve()
        if base.resolve() != expected_base:
            raise PrepError("E_OUTSIDE_ROOT",
                            "运行时目录必须是 " + str(expected_base))
        if (root / ".s2-replay").is_symlink() or (root / ".s2-replay" / "evolve").is_symlink():
            raise PrepError("E_OUTSIDE_ROOT",
                            "拒绝在 .s2-replay 是符号链接的检出里写实验配置包")
        result = ACTIONS[args.action](root, base, payload)
    except PrepError as exc:
        # 可照做的业务错误也走 0：host 把 JSON 原样交给面板，界面显示原因；
        # 只有参数错/未预期异常才是 2。
        print(json.dumps({"ok": False, "error": {"code": exc.code,
                                                 "message": str(exc),
                                                 "details": exc.details}},
                         ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": {"code": "E_INTERNAL",
                                                 "message": str(exc)}},
                         ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
