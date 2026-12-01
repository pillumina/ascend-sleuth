#!/usr/bin/env python3
"""rsi_observatory.py —— 实验台的只读数据桥。

面板（``dsh-plugins/dsh-rsi-observatory``）不读 JSONL，也不解析实验事件：它经 shell 调本脚本，
本脚本只用 ``evolve.store`` 的 ``open_store()`` / ``read()`` / ``history()`` 取证，输出一份归一化
的 JSON。换后端（``sleuth.config.yaml 的 ``evolution.store`` / ``SLEUTH_RSI_STORE_*``）时面板不用改。

为什么不在面板里读文件：存储层已经拆成端口（``store/ports.py``），默认才是本地 JSONL；直接读文件
会把面板绑死在 ``local`` 后端上，也绕开 ``RSIEvent.validate()`` 的 schema 校验。同理，本脚本不读
``conclusions.jsonl`` / ``experiments.jsonl`` / ``proposals.jsonl`` 这些投影——权威流只有 RSIStore。

用法：
  python3 scripts/rsi_observatory.py list --json [--root <检出>] [--base <evolve 目录>]
  python3 scripts/rsi_observatory.py detail --experiment <事件或实验 id> --json --root <检出>
  python3 scripts/rsi_observatory.py compare --experiment A --experiment B --json
  python3 scripts/rsi_observatory.py export --out <目录> --actor <发布者> [--include-diff]

退出码：0 成功；2 参数错；3 store 不可读（坏 JSON 行 / 未知后端）；4 找不到该实验；
5 导出被拒绝（内容冲突，或含本机路径）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli import main_entry  # noqa: E402
from exec_log_path import resolve_checkout_dir  # noqa: E402
from evolve.store import KINDS, SCHEMA as STORE_SCHEMA, open_store, sha256_text  # noqa: E402

VIEW_SCHEMA = "rsi-observatory-v1"
EXPORT_SCHEMA = "rsi-observatory-export-v1"
MANIFEST_SCHEMA = "rsi-observatory-manifest-v1"
STRING_LIMIT = 4000
MISSING_STAGE = "store 里没有这个阶段"


class ObservatoryNotFound(ValueError):
    """请求的事件 / 实验不在 store 里。"""


class ObservatoryArgs(ValueError):
    """命令参数不成立（例如只给了一个实验做比较）。"""


class ObservatoryConflict(ValueError):
    """导出内容与已发布的同名记录不同，或含不允许发布的本地路径。"""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def resolve_base(root: Optional[str], base: Optional[str]) -> Path:
    """``--base`` 直指 evolve 目录；否则用与 CLI 同一条主检出锚点（worktree 也能读到共享那份）。"""
    if base:
        return Path(base).expanduser()
    anchor = Path(root).expanduser() if root else Path.cwd()
    path, _where, _rel = resolve_checkout_dir("evolve", anchor)
    if path is None:  # 名字不认识时才会发生；保留与 CLI 相同的退化
        return anchor / ".s2-replay" / "evolve"
    return path


def clip_text(value: Any, limit: int = STRING_LIMIT) -> Tuple[Any, bool]:
    """递归截断长字符串：事件里嵌着完整 proposal，``artifact.diff`` 可达几十 KB。"""
    if isinstance(value, str):
        if len(value) > limit:
            return value[:limit] + "\n…（已截断）", True
        return value, False
    if isinstance(value, list):
        out_list: List[Any] = []
        truncated = False
        for item in value:
            clipped, flag = clip_text(item, limit)
            out_list.append(clipped)
            truncated = truncated or flag
        return out_list, truncated
    if isinstance(value, dict):
        out_map: Dict[str, Any] = {}
        truncated = False
        for key, item in value.items():
            clipped, flag = clip_text(item, limit)
            out_map[key] = clipped
            truncated = truncated or flag
        return out_map, truncated
    return value, False


def dict_of(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def text_of(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def number_of(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def build_source(store: Any) -> Dict[str, Any]:
    return {
        "base": str(store.base),
        "backend": str(getattr(store.config, "backend", "") or ""),
        "path": str(store.path) if store.path is not None else None,
        "storeSchema": STORE_SCHEMA,
        "kinds": list(KINDS),
    }


def experiment_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """只取 experiment 事件，按时间倒序；同秒按 event_id 稳定。"""
    out = [row for row in rows if row.get("kind") == "experiment"]
    out.sort(key=lambda row: (str(row.get("at") or ""), str(row.get("event_id") or "")),
              reverse=True)
    return out


def decision_of(data: Dict[str, Any]) -> str:
    experiment = dict_of(data.get("experiment"))
    conclusion = dict_of(data.get("conclusion"))
    rollout = dict_of(data.get("rollout"))
    return (text_of(experiment.get("decision")) or text_of(conclusion.get("decision"))
            or text_of(rollout.get("decision")))


def rolled_back_of(data: Dict[str, Any]) -> bool:
    proposal = dict_of(data.get("proposal"))
    rollout = dict_of(data.get("rollout"))
    return bool(proposal.get("rolled_back")) or bool(rollout.get("rolled_back"))


def paired_of(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    experiment = dict_of(data.get("experiment"))
    conclusion = dict_of(data.get("conclusion"))
    paired = experiment.get("paired")
    if isinstance(paired, dict) and all(key in paired for key in ("b", "c", "n")):
        return {"b": paired.get("b"), "c": paired.get("c"), "n": paired.get("n")}
    if any(key in conclusion for key in ("b", "c", "n")):
        return {"b": conclusion.get("b"), "c": conclusion.get("c"), "n": conclusion.get("n")}
    return None


def score_of(data: Dict[str, Any], side: str) -> Optional[float]:
    experiment = dict_of(data.get("experiment"))
    item = dict_of(experiment.get(side))
    return number_of(item.get("score"))


def phase_of(data: Dict[str, Any]) -> str:
    """事件阶段：搜索记录是 ``search``，旧记录没有该字段，按验证记录处理。"""
    return text_of(data.get("phase")) or "validation"


def run_id_of(data: Dict[str, Any]) -> str:
    return text_of(data.get("run_id"))


def source_of(data: Dict[str, Any]) -> Dict[str, str]:
    """来源字段：验证记录放在 experiment 里，搜索记录放在事件顶层。两处都读。"""
    experiment = dict_of(data.get("experiment"))
    out: Dict[str, str] = {}
    for key in ("source_experiment_id", "source_run_id", "source_candidate_id",
                "source_revision", "actor", "purpose"):
        value = text_of(experiment.get(key)) or text_of(data.get(key))
        if value:
            out[key] = value
    return out


def missing_of(data: Dict[str, Any]) -> List[str]:
    experiment = dict_of(data.get("experiment"))
    raw = experiment.get("missing")
    if not isinstance(raw, list):
        raw = data.get("missing")
    return [str(item) for item in (raw or []) if str(item).strip()]


def scoring_of(data: Dict[str, Any]) -> Optional[Dict[str, str]]:
    experiment = dict_of(data.get("experiment"))
    raw = experiment.get("scoring")
    if not isinstance(raw, dict):
        raw = data.get("scoring")
    if not isinstance(raw, dict):
        return None
    fields = {key: text_of(raw.get(key)) for key in ("id", "version", "scale", "direction")}
    if not fields["id"]:
        return None
    return {key: value for key, value in fields.items() if value}


def primary_score_of(data: Dict[str, Any]) -> Optional[float]:
    """搜索记录的主臂读数：优先用实验级 eval 均分，缺失则取主臂 best_score。"""
    search = dict_of(data)
    primary = text_of(search.get("primary_arm"))
    rounds = search.get("rounds") if isinstance(search.get("rounds"), list) else []
    for item in rounds:
        if not isinstance(item, dict) or text_of(item.get("arm")) != primary:
            continue
        score = number_of(item.get("eval_score"))
        return score if score is not None else number_of(item.get("best_score"))
    return None


def row_gaps(data: Dict[str, Any]) -> List[str]:
    """列表行只放轻量缺口；完整缺口在 detail 里算。"""
    if phase_of(data) == "search":
        gaps: List[str] = []
        if not text_of(data.get("stop_reason")):
            gaps.append("unknown_stop_reason")
        for name in missing_of(data):
            gaps.append("missing_" + name)
        return gaps
    gaps = []
    if not dict_of(data.get("conclusion")):
        gaps.append("no_conclusion")
    if not decision_of(data):
        gaps.append("unknown_decision")
    if rolled_back_of(data):
        gaps.append("rolled_back")
    return gaps


def build_stages(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """优先读实验记录里的 stage_reports；旧记录才回退到字段派生。"""
    proposal = dict_of(data.get("proposal"))
    experiment = dict_of(data.get("experiment"))
    recorded = experiment.get("stage_reports")
    if isinstance(recorded, list) and recorded:
        stages = []
        for item in recorded:
            if not isinstance(item, dict) or not text_of(item.get("id")):
                continue
            stages.append({
                "id": text_of(item.get("id")),
                "label": text_of(item.get("label")) or text_of(item.get("id")),
                "state": text_of(item.get("state")) or "empty",
                "summary": text_of(item.get("summary")),
                "fields": [str(field) for field in (item.get("fields") or [])
                           if str(field).strip()],
            })
        if stages:
            return stages
    experiment = dict_of(data.get("experiment"))
    conclusion = dict_of(data.get("conclusion"))
    rollout = dict_of(data.get("rollout"))

    def node(stage_id: str, label: str, fields: List[str], summary: str) -> Dict[str, Any]:
        if not fields:
            return {"id": stage_id, "label": label, "state": "empty", "fields": [],
                    "summary": MISSING_STAGE}
        return {"id": stage_id, "label": label, "state": "evidence", "fields": fields,
                "summary": summary}

    sample_ids = [str(item) for item in (experiment.get("samples") or []) if str(item)]
    stages: List[Dict[str, Any]] = [
        node("attribute", "问题归因", sample_ids,
             "使用 {} 个真实样本：{}".format(len(sample_ids), "、".join(sample_ids))),
        node("select_region", "改动范围",
             [str(experiment.get("target_component"))] if experiment.get("target_component") else [],
             "目标组件：{}".format(experiment.get("target_component") or "未记录")),
        node("select_candidate", "候选选择",
             [str(item) for item in (
                 dict_of(proposal.get("candidate")).get("candidate_id"),
                 dict_of(proposal.get("candidate")).get("file"),
                 dict_of(proposal.get("candidate")).get("base_rev"),
             ) if item],
             "候选：{}".format(dict_of(proposal.get("candidate")).get("candidate_id") or "未记录")),
    ]

    propose_fields = [f"data.proposal.{key}" for key in ("artifact", "expected", "risk", "rollback")
                      if proposal.get(key)]
    files = dict_of(proposal.get("artifact")).get("files")
    file_count = len(files) if isinstance(files, list) else 0
    propose_summary = "{} · {} 个文件 · 预期{}".format(
        text_of(proposal.get("target")) or "目标未写",
        file_count,
        "已写" if proposal.get("expected") else "未写",
    )
    stages.append(node("propose", "提案", propose_fields, propose_summary))

    execute_fields = [f"data.rollout.{key}" for key in ("arms", "samples", "workspace")
                      if rollout.get(key) not in (None, "", {}, [])]
    arms = dict_of(rollout.get("arms"))
    if arms:
        execute_summary = "baseline {} / candidate {} 条 rollout".format(
            arms.get("baseline", "—"), arms.get("candidate", "—"))
    else:
        execute_summary = "没有 arms 计数"
    stages.append(node("execute", "执行", execute_fields, execute_summary))

    judge_fields = []
    if experiment.get("baseline"):
        judge_fields.append("data.experiment.baseline")
    if experiment.get("candidate"):
        judge_fields.append("data.experiment.candidate")
    if experiment.get("samples"):
        judge_fields.append("data.experiment.samples")
    if conclusion.get("b") is not None or conclusion.get("c") is not None:
        judge_fields.append("data.conclusion.b/c/n")
    baseline = score_of(data, "baseline")
    candidate = score_of(data, "candidate")
    if baseline is not None or candidate is not None:
        judge_summary = "均分 baseline {} / candidate {}".format(
            "—" if baseline is None else f"{baseline:.4f}",
            "—" if candidate is None else f"{candidate:.4f}",
        )
    elif paired_of(data):
        paired = paired_of(data) or {}
        judge_summary = "b={} c={} n={}".format(paired.get("b"), paired.get("c"), paired.get("n"))
    else:
        judge_summary = "没有评分记录"
    stages.append(node("judge", "评分", judge_fields, judge_summary))

    gate_fields = [f"data.conclusion.{key}" for key in ("decision", "reason", "alpha_eff", "p_value")
                   if conclusion.get(key) not in (None, "")]
    if gate_fields:
        gate_summary = text_of(conclusion.get("decision")) or "未记录判定"
        reason = text_of(conclusion.get("reason"))
        if reason:
            gate_summary += " · " + (reason if len(reason) <= 60 else reason[:60] + "…")
    else:
        gate_summary = "没有判定记录"
    stages.append(node("gate", "判定", gate_fields, gate_summary))
    return stages


def build_search_stages(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """搜索记录的四段：数据集、预算与消耗、候选、停止原因。"""
    dataset = dict_of(data.get("dataset"))
    roles = dict_of(dataset.get("roles"))
    digests = dict_of(dataset.get("sample_digests"))
    sample_ids = sorted(digests)
    missing_samples = [str(item) for item in (dataset.get("missing") or [])]
    dataset_fields = [
        "{}：{}".format(role, "、".join(str(item) for item in ids or []))
        for role, ids in roles.items()
    ]
    if missing_samples:
        dataset_fields.append("缺内容摘要：" + "、".join(missing_samples))
    dataset_summary = "{} 个样本 · {} 个角色".format(len(sample_ids), len(roles)) \
        if roles else "没有记录样本角色"

    usage = dict_of(data.get("usage"))
    values = dict_of(usage.get("values"))
    usage_missing = [str(item) for item in (usage.get("missing") or [])]
    usage_fields = ["{}：{}".format(key, value) for key, value in values.items()]
    if usage_missing:
        usage_fields.append("未知：" + "、".join(usage_missing))
    budget = dict_of(data.get("budget"))
    usage_summary = " · ".join(
        "{} {}".format(key, value) for key, value in values.items()
    ) or "没有消耗记录"
    usage_summary += "（{} 个臂各自预算见事件）".format(len(budget)) if budget else ""

    candidates = [item for item in (data.get("candidates") or [])
                  if isinstance(item, dict)]
    scored = [item for item in candidates if number_of(item.get("mean_score")) is not None]
    best = max(scored, key=lambda item: number_of(item.get("mean_score")) or 0.0) \
        if scored else {}
    candidate_fields = [
        "{} @ {}：{}".format(text_of(item.get("candidate_id")),
                             text_of(item.get("run_id")),
                             "—" if number_of(item.get("mean_score")) is None
                             else "{:.4f}".format(number_of(item.get("mean_score")) or 0.0))
        for item in candidates[:12]
    ]
    candidate_summary = "{} 个候选".format(len(candidates))
    if best:
        candidate_summary += " · 最高 {}（{}）".format(
            "{:.4f}".format(number_of(best.get("mean_score")) or 0.0),
            text_of(best.get("candidate_id")))

    rounds = [item for item in (data.get("rounds") or []) if isinstance(item, dict)]
    stop_fields = [
        "{}：{}".format(text_of(item.get("arm")), text_of(item.get("stop_reason")) or "未记录")
        for item in rounds
    ]
    stop_summary = text_of(data.get("stop_reason")) or "未记录停止原因"

    return [
        {"id": "dataset", "label": "数据集",
         "state": "recorded" if dataset_fields else "empty",
         "summary": dataset_summary, "fields": dataset_fields},
        {"id": "budget", "label": "预算与消耗",
         "state": "recorded" if values else "empty",
         "summary": usage_summary, "fields": usage_fields},
        {"id": "candidates", "label": "候选",
         "state": "recorded" if candidates else "empty",
         "summary": candidate_summary, "fields": candidate_fields},
        {"id": "stop", "label": "停止",
         "state": "recorded" if stop_summary != "未记录停止原因" else "empty",
         "summary": stop_summary, "fields": stop_fields},
    ]


def _search_gaps(data: Dict[str, Any], history: List[Dict[str, Any]]) -> List[str]:
    gaps: List[str] = []
    if not text_of(data.get("stop_reason")):
        gaps.append("unknown_stop_reason")
    candidates = [item for item in (data.get("candidates") or []) if isinstance(item, dict)]
    if not candidates:
        gaps.append("no_candidates")
    if any(not text_of(item.get("text_digest")) for item in candidates):
        gaps.append("candidate_without_digest")
    if not dict_of(data.get("dataset")):
        gaps.append("no_dataset")
    for name in missing_of(data):
        gaps.append("missing_" + name)
    search_events = [row for row in history
                     if row.get("kind") == "experiment"
                     and phase_of(dict_of(row.get("data"))) == "search"]
    if len(search_events) > 1:
        gaps.append("id_collision")
    return gaps


def build_gaps(data: Dict[str, Any], history: List[Dict[str, Any]]) -> List[str]:
    if phase_of(data) == "search":
        return _search_gaps(data, history)
    gaps: List[str] = []
    conclusion = dict_of(data.get("conclusion"))
    if not conclusion:
        gaps.append("no_conclusion")
    elif not conclusion.get("cost"):
        gaps.append("no_cost")
    if not decision_of(data):
        gaps.append("unknown_decision")
    if not dict_of(data.get("rollout")):
        gaps.append("no_rollout")
    if rolled_back_of(data):
        gaps.append("rolled_back")
    # 新增的评分定义、Diff 摘要与 missing 只作为 detail 的独立字段返回，不改旧缺口词表：
    # dsh 面板按已知词表翻译，未知词会原样显示成英文代码。
    experiment_events = [row for row in history if row.get("kind") == "experiment"]
    if len(experiment_events) > 1:
        gaps.append("id_collision")
    return gaps


def event_summary(row: Dict[str, Any]) -> str:
    kind = text_of(row.get("kind"))
    data = dict_of(row.get("data"))
    if kind == "experiment":
        if phase_of(data) == "search":
            return "搜索记录 · " + (text_of(data.get("stop_reason")) or "停止原因未记录")
        return "实验记录 · " + (decision_of(data) or "未判定")
    if kind == "proposal":
        return "提案 " + (text_of(dict_of(data.get("proposal")).get("id"))
                         or text_of(data.get("id")))
    if kind == "decision":
        return "判定 " + (decision_of(data) or text_of(data.get("decision")) or "未记录")
    if kind == "rollout":
        return "执行记录 " + (decision_of(data) or text_of(data.get("decision")) or "未记录")
    if kind == "archive":
        delivery = dict_of(data.get("delivery"))
        if delivery:
            return "PR 关联 {}#{}".format(text_of(delivery.get("repo")),
                                          delivery.get("number") or "?")
        return "归档记录"
    return kind or "事件"


def event_row(row: Dict[str, Any]) -> Dict[str, Any]:
    data, truncated = clip_text(dict_of(row.get("data")))
    return {
        "eventId": str(row.get("event_id") or ""),
        "kind": str(row.get("kind") or ""),
        "at": str(row.get("at") or ""),
        "proposalId": row.get("proposal_id"),
        "experimentId": row.get("experiment_id"),
        "summary": event_summary(row),
        "data": data,
        "truncated": truncated,
    }


def search_row(row: Dict[str, Any], rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """搜索记录单独成列：dsh 面板只读 experiments 列表，不认识这一列也不会坏。"""
    data = dict_of(row.get("data"))
    experiment_id = str(row.get("experiment_id") or "")
    candidates = [item for item in (data.get("candidates") or []) if isinstance(item, dict)]
    return {
        "eventId": str(row.get("event_id") or ""),
        "at": str(row.get("at") or ""),
        "experimentId": experiment_id,
        "phase": "search",
        "runId": run_id_of(data),
        "title": (text_of(data.get("purpose")) or text_of(data.get("component"))
                  or "(未命名搜索)"),
        "target": text_of(data.get("target")),
        "component": text_of(data.get("component")),
        "primaryScore": primary_score_of(data),
        "stopReason": text_of(data.get("stop_reason")),
        "algorithm": dict_of(data.get("algorithm")),
        "candidates": len(candidates),
        "missing": missing_of(data),
        "source": source_of(data),
        "delivery": delivery_for(rows, str(row.get("proposal_id") or ""), experiment_id),
        "gaps": row_gaps(data),
    }


def build_list(rows: List[Dict[str, Any]], source: Dict[str, Any]) -> Dict[str, Any]:
    experiments: List[Dict[str, Any]] = []
    searches: List[Dict[str, Any]] = []
    proposals: Dict[str, Dict[str, Any]] = {}
    events = experiment_rows(rows)
    for row in events:
        data = dict_of(row.get("data"))
        if phase_of(data) == "search":
            searches.append(search_row(row, rows))
            continue
        proposal = dict_of(data.get("proposal"))
        experiment = dict_of(data.get("experiment"))
        experiment_id = str(row.get("experiment_id") or "")
        proposal_id = str(row.get("proposal_id") or proposal.get("id") or "")
        at = str(row.get("at") or "")
        context = experiment.get("sample_context")
        context = context if isinstance(context, list) else []
        problem = ""
        for item in context:
            if isinstance(item, dict) and text_of(item.get("title")):
                problem = text_of(item.get("title"))
                break
        experiments.append({
            "eventId": str(row.get("event_id") or ""),
            "at": at,
            "experimentId": experiment_id,
            "proposalId": proposal_id,
            "phase": phase_of(data),
            "runId": run_id_of(data),
            "title": (text_of(proposal.get("summary")) or text_of(experiment.get("summary"))
                      or text_of(data.get("purpose"))
                      or text_of(data.get("component")) or "(未命名实验)"),
            "problem": problem,
            "sampleContext": context,
            "target": (text_of(proposal.get("target"))
                       or text_of(experiment.get("target_kind"))
                       or text_of(data.get("target"))),
            "component": (text_of(proposal.get("component"))
                          or text_of(experiment.get("target_component"))
                          or text_of(data.get("component"))),
            "decision": decision_of(data),
            "baselineScore": score_of(data, "baseline"),
            "candidateScore": score_of(data, "candidate"),
            "scoring": scoring_of(data),
            "missing": missing_of(data),
            "source": source_of(data),
            "delivery": delivery_for(rows, proposal_id, experiment_id),
            "paired": paired_of(data),
            "rolledBack": rolled_back_of(data),
            "gaps": row_gaps(data),
        })
        if not proposal_id:
            continue
        item = proposals.get(proposal_id)
        if item is None:
            item = {
                "proposalId": proposal_id,
                "title": text_of(proposal.get("summary")) or "(未命名提案)",
                "problem": problem,
                "target": text_of(proposal.get("target")),
                "component": text_of(proposal.get("component")),
                "eventId": str(row.get("event_id") or ""),
                "at": at,
                "status": text_of(proposal.get("status")),
                "decision": decision_of(data),
                "artifactKind": text_of(proposal.get("artifact_kind")),
                "files": list(dict_of(proposal.get("artifact")).get("files") or []),
                "expected": text_of(proposal.get("expected")),
                "risk": text_of(proposal.get("risk")),
                "rollback": text_of(proposal.get("rollback")),
                "rolledBack": rolled_back_of(data),
                "experimentIds": [],
            }
            proposals[proposal_id] = item
        if experiment_id and experiment_id not in item["experimentIds"]:
            item["experimentIds"].append(experiment_id)

    proposal_list = sorted(proposals.values(),
                           key=lambda item: (str(item.get("at") or ""),
                                             str(item.get("proposalId") or "")),
                           reverse=True)
    other_events = len(rows) - len(events)
    return {
        "schema": VIEW_SCHEMA,
        "generatedAt": now_iso(),
        "source": source,
        "counts": {"events": len(rows), "experiments": len(experiments),
                   "proposals": len(proposal_list), "searches": len(searches)},
        "experiments": experiments,
        "searches": searches,
        "proposals": proposal_list,
        "warnings": ([f"有 {other_events} 条非 experiment 事件不在列表里（history 里仍可查看）"]
                     if other_events else []),
    }


def find_target(rows: List[Dict[str, Any]], key: str) -> Dict[str, Any]:
    events = experiment_rows(rows)
    for row in events:
        if str(row.get("event_id") or "") == key:
            return row
    for row in events:
        if str(row.get("experiment_id") or "") == key:
            return row
    raise ObservatoryNotFound("store 里没有 experiment {!r}".format(key))


def build_detail(rows: List[Dict[str, Any]], store: Any, key: str,
                 source: Dict[str, Any]) -> Dict[str, Any]:
    target = find_target(rows, key)
    data = dict_of(target.get("data"))
    experiment_id = str(target.get("experiment_id") or "")
    if experiment_id:
        history = store.history(experiment_id=experiment_id)
    else:
        history = [target]

    proposal, proposal_truncated = clip_text(dict_of(data.get("proposal")))
    record, record_truncated = clip_text(dict_of(data.get("experiment")))
    conclusion, conclusion_truncated = clip_text(dict_of(data.get("conclusion")))
    rollout, rollout_truncated = clip_text(dict_of(data.get("rollout")))

    phase = phase_of(data)
    search, search_truncated = clip_text(data) if phase == "search" else (None, False)
    return {
        "schema": VIEW_SCHEMA,
        "generatedAt": now_iso(),
        "source": source,
        "experiment": {
            "eventId": str(target.get("event_id") or ""),
            "at": str(target.get("at") or ""),
            "experimentId": experiment_id,
            "proposalId": str(target.get("proposal_id") or ""),
            "phase": phase,
            "runId": run_id_of(data),
        },
        "proposal": proposal,
        "record": record,
        "conclusion": conclusion,
        "rollout": rollout,
        "search": search,
        "sourceRefs": source_of(data),
        "scoring": scoring_of(data),
        "missing": missing_of(data),
        "delivery": delivery_for(rows, str(target.get("proposal_id") or ""),
                                 experiment_id),
        "stages": (build_search_stages(data) if phase == "search"
                   else build_stages(data)),
        "history": [event_row(row) for row in history],
        "gaps": build_gaps(data, history),
        "truncated": any((proposal_truncated, record_truncated,
                          conclusion_truncated, rollout_truncated, search_truncated)),
        "notes": ["验证记录按七个环节排列；搜索记录按数据集、消耗、候选与停止排列。",
                  "数据只来自实验记录库（RSIStore），不读派生文件。"],
    }


def samples_of(data: Dict[str, Any]) -> List[str]:
    """验证记录用自己的 samples；搜索记录用 dataset.roles 里的样本 id。"""
    samples = dict_of(data.get("experiment")).get("samples")
    if isinstance(samples, list) and samples:
        return [str(item) for item in samples if str(item).strip()]
    out: List[str] = []
    for ids in dict_of(dict_of(data.get("dataset")).get("roles")).values():
        for sample_id in ids or []:
            text = str(sample_id)
            if text and text not in out:
                out.append(text)
    return out


def algorithm_of(data: Dict[str, Any]) -> Dict[str, str]:
    experiment = dict_of(data.get("experiment"))
    algorithm = dict_of(data.get("algorithm"))
    return {
        "id": (text_of(experiment.get("algorithm")) or text_of(algorithm.get("id"))),
        "version": (text_of(experiment.get("algorithm_version"))
                    or text_of(algorithm.get("version"))),
    }


def model_of(data: Dict[str, Any]) -> Dict[str, str]:
    model = dict_of(data.get("model"))
    experiment = dict_of(data.get("experiment"))
    return {
        "id": text_of(model.get("id")) or text_of(experiment.get("model")),
        "revision": text_of(model.get("revision")),
    }


def budget_of(data: Dict[str, Any]) -> Dict[str, Any]:
    experiment = dict_of(data.get("experiment"))
    budget = experiment.get("budget")
    if isinstance(budget, dict):
        return budget
    raw = data.get("budget")
    return raw if isinstance(raw, dict) else {}


def usage_of(data: Dict[str, Any]) -> Dict[str, Any]:
    raw = dict_of(data.get("usage"))
    return {
        "values": dict_of(raw.get("values")),
        "missing": [str(item) for item in (raw.get("missing") or [])],
    }


def per_sample_of(data: Dict[str, Any], side: str) -> Dict[str, float]:
    """逐样本分数按数值读，不缩成 0/1：连续 fitness 也要能并列展示。"""
    item = dict_of(dict_of(data.get("experiment")).get(side))
    raw = item.get("per_sample")
    out: Dict[str, float] = {}
    if not isinstance(raw, dict):
        return out
    for sample_id, value in raw.items():
        number = number_of(value)
        if number is not None:
            out[str(sample_id)] = number
    return out


def summarize_event(row: Dict[str, Any]) -> Dict[str, Any]:
    """compare 与 export 共用的读侧摘要：只读事件，不补值。"""
    data = dict_of(row.get("data"))
    experiment = dict_of(data.get("experiment"))
    proposal = dict_of(data.get("proposal"))
    phase = phase_of(data)
    return {
        "eventId": str(row.get("event_id") or ""),
        "experimentId": str(row.get("experiment_id") or ""),
        "proposalId": str(row.get("proposal_id") or proposal.get("id") or ""),
        "at": str(row.get("at") or ""),
        "phase": phase,
        "runId": run_id_of(data),
        "title": (text_of(proposal.get("summary")) or text_of(experiment.get("summary"))
                  or text_of(data.get("purpose"))
                  or text_of(data.get("component")) or "(未命名实验)"),
        "target": (text_of(proposal.get("target")) or text_of(experiment.get("target_kind"))
                   or text_of(data.get("target"))),
        "component": (text_of(proposal.get("component"))
                      or text_of(experiment.get("target_component"))
                      or text_of(data.get("component"))),
        "evalProfile": text_of(experiment.get("eval_profile_id")),
        "decision": decision_of(data),
        "stopReason": text_of(data.get("stop_reason")),
        "scoring": scoring_of(data),
        "judgeSha256": text_of(experiment.get("judge_sha256")),
        "samples": samples_of(data),
        "algorithm": algorithm_of(data),
        "model": model_of(data),
        "budget": budget_of(data),
        "usage": usage_of(data),
        "missing": missing_of(data),
        "randomSeed": data.get("random_seed"),
        "source": source_of(data),
        "baselineScore": score_of(data, "baseline"),
        "candidateScore": score_of(data, "candidate"),
        "primaryScore": primary_score_of(data) if phase == "search" else None,
        "paired": paired_of(data),
        "perSample": {"baseline": per_sample_of(data, "baseline"),
                      "candidate": per_sample_of(data, "candidate")},
        "candidates": [item for item in (data.get("candidates") or [])
                       if isinstance(item, dict)],
        "rounds": [item for item in (data.get("rounds") or [])
                   if isinstance(item, dict)],
    }


def _stable(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _scoring_key(scoring: Optional[Dict[str, str]]) -> Optional[str]:
    if not scoring:
        return None
    return _stable({key: scoring.get(key, "") for key in
                    ("id", "version", "scale", "direction")})


def _score_row(item: Dict[str, Any], same_scoring: bool) -> Dict[str, Any]:
    baseline = item["baselineScore"]
    candidate = item["candidateScore"]
    delta = None
    if (same_scoring and item["phase"] == "validation" and item["scoring"]
            and baseline is not None and candidate is not None):
        delta = round(candidate - baseline, 9)
    return {
        "eventId": item["eventId"],
        "experimentId": item["experimentId"],
        "phase": item["phase"],
        "title": item["title"],
        "baseline": baseline,
        "candidate": candidate,
        "primary": item["primaryScore"],
        "delta": delta,
        "paired": item["paired"],
        "decision": item["decision"],
        "stopReason": item["stopReason"],
    }


def _scoring_compatible(selected: List[Dict[str, Any]]) -> bool:
    """评分定义一致且判定文件相同，才允许计算差值。"""
    keys = {_scoring_key(item["scoring"]) for item in selected}
    if len(keys) != 1 or None in keys:
        return False
    judges = [text_of(item.get("judgeSha256")) for item in selected]
    if any(judges) and not all(judges):
        return False
    return len({judge for judge in judges if judge}) <= 1


def _per_sample_table(selected: List[Dict[str, Any]]) -> Dict[str, Any]:
    if any(not item["perSample"]["baseline"] or not item["perSample"]["candidate"]
           for item in selected):
        return {"available": False, "samples": [], "rows": [],
                "reason": "至少一个实验没有逐样本分数；不生成逐样本表。"}
    sample_sets = [set(item["perSample"]["baseline"]) for item in selected]
    common = sorted(set.intersection(*sample_sets)) if sample_sets else []
    if not common:
        return {"available": False, "samples": [], "rows": [],
                "reason": "这些实验没有共同样本；不生成逐样本表。"}
    comparable = _scoring_compatible(selected)
    rows = []
    for sample_id in common:
        cells = []
        for item in selected:
            before = item["perSample"]["baseline"].get(sample_id)
            after = item["perSample"]["candidate"].get(sample_id)
            cells.append({
                "eventId": item["eventId"],
                "baseline": before,
                "candidate": after,
                "delta": (round(after - before, 9)
                          if comparable and before is not None and after is not None
                          else None),
            })
        rows.append({"sample": sample_id, "cells": cells})
    return {"available": True, "samples": common, "rows": rows,
            "reason": ("" if comparable
                       else "评分定义或判定文件不一致；只并列展示数值，不计算差值。")}


def _comparability(selected: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []

    def add(check_id: str, level: str, title: str, detail: str) -> None:
        checks.append({"id": check_id, "level": level, "title": title, "detail": detail})

    phases = {item["phase"] for item in selected}
    if len(phases) > 1:
        add("phase", "error", "阶段不同",
            "搜索记录是连续评分的搜索过程，验证记录是逐样本 0/1 的配对判定；"
            "两边的分数定义不同，不能放在一起比优劣。")
    targets = {item["target"] for item in selected}
    if len(targets) > 1:
        add("target", "error", "优化对象不同", "、".join(sorted(targets)))
    components = {item["component"] for item in selected}
    if len(components) > 1:
        add("component", "warn", "目标组件不同", "、".join(sorted(components)))

    keys = {_scoring_key(item["scoring"]) for item in selected}
    if keys == {None}:
        add("scoring", "manual", "评分定义未记录",
            "这些记录都没写评分定义（id/version/scale/direction）；只并列展示数值，"
            "不判断哪次更好。")
    elif None in keys:
        add("scoring", "error", "部分记录没有评分定义",
            "同一组里有的记录写了评分定义、有的没写；无法确认分数按同一个定义计算。")
    elif len(keys) > 1:
        add("scoring", "error", "评分定义不同",
            "评分 id、版本、计分方式或方向不一致；不计算差值。")

    profiles = {item["evalProfile"] for item in selected if item["evalProfile"]}
    if len(profiles) > 1:
        add("evaluator", "error", "评测面不同", "、".join(sorted(profiles)))

    sample_sets = [set(item["samples"]) for item in selected]
    union = set().union(*sample_sets) if sample_sets else set()
    common = set.intersection(*sample_sets) if sample_sets else set()
    if len(union) != len(common):
        add("samples", "warn", "样本集不完全相同",
            "并集 {} 条，交集 {} 条；两次的样本构成不同。".format(
                len(union), len(common)))

    algorithms = {_stable(item["algorithm"]) for item in selected}
    if len(algorithms) > 1:
        add("algorithm", "info", "算法不同", "这是算法对照；不同算法的预算统计方式不同。")

    models = {_stable(item["model"]) for item in selected}
    if all(not item["model"]["id"] for item in selected):
        add("model", "manual", "模型未记录",
            "这些记录都没有记实际调用的模型；不能把它当成同一模型下的对照。")
    elif any(not item["model"]["id"] for item in selected):
        add("model", "manual", "部分记录没有模型",
            "同一组里有的记录写了模型、有的没写；无法确认是否同一模型。")
    elif len(models) > 1:
        add("model", "warn", "模型不同",
            "模型不同时，分数差不能全部归因于改动或算法。")

    judges = [text_of(item.get("judgeSha256")) for item in selected]
    if any(judges) and not all(judges):
        add("judge", "manual", "部分记录没有判定文件摘要",
            "同一组里有的记录写了 judge 文件摘要、有的没写；无法确认是否同一套判定。")
    elif len({judge for judge in judges if judge}) > 1:
        add("judge", "error", "判定文件不同",
            "这几次实验用的 judge 文件摘要不同；不计算差值。")

    budgets = [item["budget"] for item in selected]
    if all(not budget for budget in budgets):
        add("budget", "manual", "预算未记录", "这些记录没有预算字段。")
    elif len({_stable(budget) for budget in budgets}) > 1:
        add("budget", "warn", "预算不同",
            "预算不同时，分数差不能全部归因于改动或算法。")

    seeds = [item["randomSeed"] for item in selected if item["phase"] == "search"]
    if seeds and len({_stable(seed) for seed in seeds}) > 1:
        add("seed", "warn", "随机种子不同", "随机波动会混进比较。")

    if not _per_sample_table(selected)["available"]:
        add("per_sample", "manual", "缺逐样本分数",
            "没有共同样本或缺少逐样本分数；不生成配对表。")
    return checks


def build_compare(rows: List[Dict[str, Any]], keys: List[str],
                  source: Dict[str, Any]) -> Dict[str, Any]:
    """并列比较两次以上实验：条件表、读数、逐样本表与可比性检查。

    只比较、不排名：条件不同时保留数值，不给出哪次更好的结论。
    """
    keys = [str(key) for key in keys if str(key).strip()]
    if len(keys) < 2:
        raise ObservatoryArgs("compare 至少需要两个 --experiment")
    selected = [summarize_event(find_target(rows, key)) for key in keys]
    condition_names = ("phase", "target", "component", "evalProfile", "scoring",
                       "judgeSha256", "algorithm", "model", "budget", "randomSeed")
    conditions = []
    for name in condition_names:
        values = [item.get(name) for item in selected]
        conditions.append({"key": name, "values": values,
                           "differs": len({_stable(value) for value in values}) > 1})
    checks = _comparability(selected)
    if any(check["level"] == "error" for check in checks):
        verdict = "不可直接比较"
    elif any(check["level"] in ("warn", "manual") for check in checks):
        verdict = "有条件可比"
    else:
        verdict = "条件一致，可直接比较"
    same_scoring = _scoring_compatible(selected)
    return {
        "schema": "rsi-observatory-compare-v1",
        "generatedAt": now_iso(),
        "source": source,
        "experiments": selected,
        "conditions": conditions,
        "scores": [_score_row(item, same_scoring) for item in selected],
        "perSample": _per_sample_table(selected),
        "comparability": {"verdict": verdict, "checks": checks},
        "notes": ["条件不同时只并列展示数值，不给优劣结论。",
                  "逐样本差值只在评分定义一致且记录完整时计算。"],
    }


def delivery_for(rows: List[Dict[str, Any]], proposal_id: str,
                 experiment_id: str) -> Optional[Dict[str, Any]]:
    """取最近一次 PR 关联快照；archive 事件只追加，刷新就是再写一条。"""
    found: List[Dict[str, Any]] = []
    for row in rows:
        if row.get("kind") != "archive":
            continue
        delivery = dict_of(dict_of(row.get("data")).get("delivery"))
        if not delivery:
            continue
        if proposal_id:
            # 验证记录按提案关联；archive 的 experiment_id 记的是来源搜索实验，
            # 与验证实验 id 不同，不能拿来过滤。
            if str(row.get("proposal_id") or "") != proposal_id:
                continue
        elif experiment_id:
            related = str(row.get("experiment_id") or "") in ("", experiment_id)
            related = related or delivery.get("source_experiment_id") == experiment_id
            if not related:
                continue
        snapshot = {key: delivery.get(key) for key in
                    ("repo", "number", "head_sha", "fetched_at", "url",
                     "source_experiment_id", "source_run_id", "source_candidate_id")}
        snapshot["at"] = str(row.get("at") or "")
        found.append(snapshot)
    if not found:
        return None
    found.sort(key=lambda item: (str(item.get("at") or ""),
                                 str(item.get("fetched_at") or "")))
    return found[-1]


def _export_dataset(data: Dict[str, Any]) -> Dict[str, Any]:
    dataset = dict_of(data.get("dataset"))
    return {
        "roles": dict_of(dataset.get("roles")),
        "sampleDigests": dict_of(dataset.get("sample_digests")),
        "missing": [str(item) for item in (dataset.get("missing") or [])],
    }


def _diff_stats(artifact: Dict[str, Any]) -> Dict[str, Any]:
    stats = dict_of(artifact.get("stats"))
    return {
        "files": stats.get("files") if isinstance(stats.get("files"), int) else None,
        "additions": (stats.get("additions")
                      if isinstance(stats.get("additions"), int) else None),
        "deletions": (stats.get("deletions")
                      if isinstance(stats.get("deletions"), int) else None),
    }


def export_record(row: Dict[str, Any], include_diff: bool,
                  all_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """按允许字段重建一条可发布记录；不复制事件原文，避免带出 workspace 与日志。"""
    summary = summarize_event(row)
    data = dict_of(row.get("data"))
    proposal = dict_of(data.get("proposal"))
    experiment = dict_of(data.get("experiment"))
    artifact = dict_of(proposal.get("artifact"))
    config = dict_of(data.get("config_snapshot"))
    diff = text_of(artifact.get("diff"))
    record = {
        "schema": EXPORT_SCHEMA,
        "eventId": summary["eventId"],
        "experimentId": summary["experimentId"],
        "proposalId": summary["proposalId"],
        "at": summary["at"],
        "phase": summary["phase"],
        "runId": summary["runId"],
        "title": summary["title"],
        "summary": (text_of(proposal.get("summary"))
                    or text_of(experiment.get("summary"))),
        "expected": text_of(proposal.get("expected")),
        "risk": text_of(proposal.get("risk")),
        "rollback": text_of(proposal.get("rollback")),
        "target": summary["target"],
        "component": summary["component"],
        "evalProfile": summary["evalProfile"],
        "decision": summary["decision"],
        "stopReason": summary["stopReason"],
        "scoring": summary["scoring"],
        "algorithm": summary["algorithm"],
        "model": summary["model"],
        "samples": summary["samples"],
        "dataset": _export_dataset(data),
        "config": {
            "policyHash": text_of(config.get("policy_hash")),
            "profile": text_of(config.get("profile")),
            "pipeline": text_of(config.get("pipeline")),
            "policy": config.get("policy") if isinstance(config.get("policy"), dict) else {},
        },
        "budget": summary["budget"],
        "usage": summary["usage"],
        "missing": summary["missing"],
        "randomSeed": summary["randomSeed"],
        "source": summary["source"],
        "scores": {"baseline": summary["baselineScore"],
                   "candidate": summary["candidateScore"],
                   "primary": summary["primaryScore"],
                   "paired": summary["paired"]},
        "perSample": {"baseline": summary["perSample"]["baseline"],
                      "candidate": summary["perSample"]["candidate"]},
        "candidates": [
            {key: item.get(key) for key in
             ("arm", "run_id", "candidate_id", "parent", "mean_score", "text_digest")}
            for item in summary["candidates"]
        ],
        "rounds": summary["rounds"],
        "delivery": delivery_for(all_rows, summary["proposalId"],
                                 summary["experimentId"]),
        "diff": {
            "sha256": text_of(experiment.get("diff_sha256")) or None,
            "baseRev": text_of(artifact.get("base_rev")) or None,
            "included": bool(include_diff),
            "stats": _diff_stats(artifact),
            "text": diff if include_diff and diff else None,
        },
    }
    _reject_local_paths(record, "record")
    return record


# 先去掉 URL，再找路径：http(s)://host/path 里的 /path 不算本机路径。
URL_PATTERN = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s\"'<>]+")
LOCAL_PATH_PATTERNS = (
    re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/]"),       # C:\ 或 C:/，可以紧贴中文
    re.compile(r"\\\\[A-Za-z0-9_.-]+[\\/]"),          # \\server\share
    re.compile(r"//[A-Za-z0-9_.-]+[/\\]"),            # //server/share
    re.compile(r"^/"),                                # 整条值以 / 开头
    re.compile(r"(^|[^A-Za-z0-9_.-])/(?:[A-Za-z0-9_.-]+/)+"),  # 嵌在文本里的 /a/b/
    re.compile(r"(?i)(^|[^A-Za-z0-9_.-])/(home|tmp|root|users|srv|usr|private|"
               r"volumes|mnt|data|var|opt|etc|workspace)(?=/|[^A-Za-z0-9_.-]|$)"),
    re.compile(r"(?i)\.s2-replay[\\/]"),
    re.compile(r"(?i)%userprofile%|\$home\b|(^|[^A-Za-z0-9_.-])~[\\/]"),
)


def _local_path_match(text: str) -> bool:
    if "file://" in text.lower():
        return True
    stripped = URL_PATTERN.sub(" ", text)
    return any(pattern.search(stripped) for pattern in LOCAL_PATH_PATTERNS)


def _reject_local_paths(value: Any, where: str) -> None:
    """检查导出内容：字符串任意位置出现本机路径或运行目录就拒绝导出。"""
    if isinstance(value, str):
        if _local_path_match(value):
            raise ObservatoryConflict(
                "导出内容在 {} 处包含本机路径或运行目录；已拒绝导出。".format(where))
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _reject_local_paths(item, "{}[{}]".format(where, index))
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and _local_path_match(key):
                raise ObservatoryConflict(
                    "导出内容在 {} 的字段名处包含本机路径；已拒绝导出。".format(where))
            _reject_local_paths(item, "{}.{}".format(where, key))


def _safe_name(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._-")
    return (cleaned or fallback)[:80]


def _read_manifest(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {"schema": MANIFEST_SCHEMA, "records": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ObservatoryConflict(
            "已有 manifest 读不出来（{}）；拒绝覆盖，请人工处理。".format(exc))
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        raise ObservatoryConflict("已有 manifest 结构不对；拒绝覆盖，请人工处理。")
    return data


def _record_digest(record: Dict[str, Any]) -> str:
    """发布内容的摘要；PR 快照单独更新，不参与冲突判断。"""
    content = {key: value for key, value in record.items() if key != "delivery"}
    return sha256_text(json.dumps(content, ensure_ascii=False, sort_keys=True))


def export_records(rows: List[Dict[str, Any]], *, out: Path, actor: str,
                   include_diff: bool) -> Dict[str, Any]:
    """把记录的允许字段写到 ``<out>/<actor>/``，并合并 manifest。

    同一发布者、同一 (experimentId, runId) 的内容摘要必须一致：一致则视为重跑，
    PR 快照刷新后可以重导；其余字段不一致就报错，不覆盖已发布的记录。
    """
    actor = str(actor or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", actor) or actor in (".", ".."):
        raise ObservatoryArgs("--actor 只能是字母/数字/._- 组成的目录名")
    out = Path(out)
    manifest_path = out / "manifest.json"
    manifest = _read_manifest(manifest_path)
    ours: List[Dict[str, Any]] = []
    written: List[str] = []
    for record_event in experiment_rows(rows):
        record = export_record(record_event, include_diff, rows)
        digest = _record_digest(record)
        # 旧记录可能没有 run_id，同一实验 id 还被复用；此时用事件 id 作运行身份，
        # 让每条旧事件各自成文件，不因编号重复而无法导出。
        run_identity = record["runId"] or record["eventId"]
        identity = (record["experimentId"] or record["eventId"], run_identity)
        for existing in manifest["records"]:
            existing_identity = (existing.get("experimentId"),
                                 existing.get("runId") or existing.get("eventId")) \
                if isinstance(existing, dict) else None
            if (isinstance(existing, dict)
                    and existing.get("namespace") == actor
                    and existing_identity == identity
                    and existing.get("digest") != digest):
                raise ObservatoryConflict(
                    "{} 下已发布过 {}/{} 的另一份内容；不覆盖，请人工确认后再导出。".format(
                        actor, identity[0] or "(无实验 id)", identity[1] or "(无 run id)"))
        # 文件名带身份摘要：长 id 截断后仍不会落到同一个文件。
        name = "{}-{}.json".format(
            _safe_name("{}__{}".format(*identity), "record")[:64],
            sha256_text("{}__{}".format(*identity))[:8])
        relative = "{}/{}".format(actor, name)
        target = out / relative
        payload = json.dumps(record, ensure_ascii=False, indent=2,
                             sort_keys=True) + "\n"
        if target.exists():
            try:
                current = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ObservatoryConflict(
                    "{} 读不出来（{}）；不覆盖，请人工处理。".format(relative, exc))
            if not isinstance(current, dict) or _record_digest(current) != digest:
                raise ObservatoryConflict(
                    "{} 已存在且内容不同；不覆盖，请人工确认后再导出。".format(relative))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload, encoding="utf-8")
        written.append(relative)
        ours.append({
            "path": relative,
            "namespace": actor,
            "eventId": record["eventId"],
            "experimentId": record["experimentId"],
            "runId": record["runId"],
            "phase": record["phase"],
            "title": record["title"],
            "at": record["at"],
            "digest": digest,
            "exportedAt": now_iso(),
        })
    kept = [item for item in manifest["records"]
            if not (isinstance(item, dict) and item.get("namespace") == actor)]
    merged = {
        "schema": MANIFEST_SCHEMA,
        "generatedAt": now_iso(),
        "records": kept + ours,
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2,
                                        sort_keys=True) + "\n", encoding="utf-8")
    return {"schema": MANIFEST_SCHEMA, "actor": actor, "manifest": str(manifest_path),
            "written": written, "records": len(ours)}


def command_list(args: argparse.Namespace) -> int:
    base = resolve_base(args.root, args.base)
    store = open_store(base)
    rows = store.read()
    payload = build_list(rows, build_source(store))
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def command_detail(args: argparse.Namespace) -> int:
    base = resolve_base(args.root, args.base)
    store = open_store(base)
    rows = store.read()
    payload = build_detail(rows, store, args.experiment, build_source(store))
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def command_compare(args: argparse.Namespace) -> int:
    base = resolve_base(args.root, args.base)
    store = open_store(base)
    rows = store.read()
    payload = build_compare(rows, args.experiment, build_source(store))
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def command_export(args: argparse.Namespace) -> int:
    base = resolve_base(args.root, args.base)
    store = open_store(base)
    rows = store.read()
    result = export_records(rows, out=Path(args.out), actor=args.actor,
                            include_diff=args.include_diff)
    print(json.dumps(result, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="实验台只读数据桥")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(target: argparse.ArgumentParser) -> None:
        target.add_argument("--root", default=None, help="检出根（默认当前目录；解析到主检出）")
        target.add_argument("--base", default=None, help="evolve 目录（跳过主检出解析，测试用）")
        target.add_argument("--json", action="store_true", help="输出 JSON（当前唯一格式）")

    listing = sub.add_parser("list", help="实验与提案索引")
    common(listing)
    listing.set_defaults(func=command_list)

    detail = sub.add_parser("detail", help="一条实验的明细与 history")
    common(detail)
    detail.add_argument("--experiment", required=True, help="事件 id（E-…）或实验 id（EX-…）")
    detail.set_defaults(func=command_detail)

    compare = sub.add_parser("compare", help="并列比较两次以上实验的条件与读数")
    common(compare)
    compare.add_argument("--experiment", action="append", required=True,
                         help="事件 id 或实验 id；至少两个")
    compare.set_defaults(func=command_compare)

    export = sub.add_parser("export", help="导出可发布的只读 JSON（按发布者命名空间）")
    common(export)
    export.add_argument("--out", required=True, help="导出根目录")
    export.add_argument("--actor", required=True, help="发布者命名空间（目录名）")
    export.add_argument("--include-diff", action="store_true",
                        help="把 Diff 文本一并导出（默认不含，人工确认后才加）")
    export.set_defaults(func=command_export)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except ObservatoryArgs as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 2
    except ObservatoryNotFound as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 4
    except ObservatoryConflict as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 5
    except Exception as exc:  # 读侧失败一律归到 3，stderr 保留原文
        print("error: {}: {}".format(type(exc).__name__, exc), file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
